"""The lines of meshes in a hidden-line drawing.

OCCT's hidden-line pass takes B-reps, and a mesh turned into one is a face
per triangle, minutes of work for a scan. A mesh is flat triangles and
straight edges, though, so what hides what is plain arithmetic: along an
edge, both the outline of a triangle and its depth change linearly.

Everything here is in the view's own frame: x and y on the paper, z toward
the viewer.
"""

from __future__ import annotations

import numpy as np

from .mesh import _CREASE_DEG, MeshShape, _weld

# How many edge and triangle pairs are worked out at a time.
_CHUNK = 1_000_000

# A faceted mesh with more edges than this is drawn by its creases and its
# outline: on paper that many are one black patch, and minutes of work.
FACETED_EDGES_UP_TO = 200_000

_NO_SEGS = np.zeros((0, 2, 3))


def to_view(points, origin, right, up, view_dir) -> np.ndarray:
    axes = np.stack([np.asarray(a, float) for a in (right, up, view_dir)], 1)
    return (np.asarray(points, float) - np.asarray(origin, float)) @ axes


def drawn_as(mesh) -> MeshShape:
    """The mesh as a drawing takes it: smooth when it has too many facets."""
    if mesh.faceted and len(mesh.triangles) * 1.5 > FACETED_EDGES_UP_TO:
        return MeshShape(mesh.vertices, mesh.triangles, mesh.normals)
    return mesh


def shared_edges(mesh) -> tuple:
    """The edges where two triangles run on smoothly into each other, which
    a mesh draws only where they are its outline: (segments, the triangles
    on either side, whether those two are wound the same way)."""
    tris = np.asarray(mesh.triangles, np.int64)
    if not len(tris) or mesh.faceted:
        return _NO_SEGS, np.zeros((0, 2), np.int64), np.zeros(0, bool)
    points, canonical = _weld(mesh.vertices)
    a = canonical[tris]
    b = a[:, [1, 2, 0]]
    low, high = np.minimum(a, b).ravel(), np.maximum(a, b).ravel()
    forward = (a < b).ravel()
    owner = np.repeat(np.arange(len(tris)), 3)
    key = low * len(points) + high
    key[low == high] = -1
    order = np.argsort(key, kind="stable")
    key = key[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    counts = np.diff(np.r_[starts, len(key)])
    first = starts[(counts == 2) & (key[starts] >= 0)]
    i, j = order[first], order[first + 1]
    pair = np.column_stack([owner[i], owner[j]])
    agree = forward[i] != forward[j]
    n = _normals(mesh.vertices[tris])
    dots = np.einsum("ij,ij->i", n[pair[:, 0]], n[pair[:, 1]])
    # the creases are drawn already, from every side
    smooth = dots >= np.cos(np.radians(_CREASE_DEG))
    ends = np.column_stack(divmod(key[first], len(points)))
    return points[ends[smooth]], pair[smooth], agree[smooth]


def _normals(corners) -> np.ndarray:
    n = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.where(size < 1e-300, 1.0, size)


def outline(mesh, view_dir, shared=None) -> np.ndarray:
    """Where a smooth mesh turns away from the viewer, as (K, 2, 3)."""
    segs, pair, agree = shared_edges(mesh) if shared is None else shared
    if not len(segs):
        return _NO_SEGS
    facing = _normals(mesh.vertices[np.asarray(mesh.triangles, np.int64)]) \
        @ np.asarray(view_dir, float) > 0
    return segs[(facing[pair[:, 0]] != facing[pair[:, 1]]) == agree]


def cut_segments(segs, origin, normal) -> np.ndarray:
    """`segs` without what lies on the side `normal` points to."""
    if not len(segs):
        return segs
    d = (segs - np.asarray(origin, float)) @ np.asarray(normal, float)
    segs, d = segs[(d <= 0).any(axis=1)], d[(d <= 0).any(axis=1)]
    out = segs.copy()
    for k in (0, 1):
        over = d[:, k] > 0
        t = d[over, k] / (d[over, k] - d[over, 1 - k])
        out[over, k] = (segs[over, k]
                        + (segs[over, 1 - k] - segs[over, k]) * t[:, None])
    return out


def cut_triangles(tris, origin, normal) -> tuple:
    """`tris` without what lies on the side `normal` points to, and the
    segments the plane cuts them along."""
    if not len(tris):
        return tris, _NO_SEGS
    d = (tris - np.asarray(origin, float)) @ np.asarray(normal, float)
    over = d > 0
    count = over.sum(axis=1)
    parts, seams = [tris[count == 0]], []
    for n in (1, 2):
        t, h = tris[count == n], d[count == n]
        if not len(t):
            continue
        # the corner that stands alone on its side first
        alone = np.argmax(over[count == n] == (n == 1), axis=1)
        turn = (alone[:, None] + np.arange(3)) % 3
        rows = np.arange(len(t))[:, None]
        t, h = t[rows, turn], h[rows, turn]
        p, q = (t[:, 0] + (t[:, k] - t[:, 0])
                * (h[:, 0] / (h[:, 0] - h[:, k]))[:, None] for k in (1, 2))
        seams.append(np.stack([p, q], axis=1))
        if n == 1:
            parts += [np.stack([p, t[:, 1], t[:, 2]], axis=1),
                      np.stack([p, t[:, 2], q], axis=1)]
        else:
            parts.append(np.stack([t[:, 0], p, q], axis=1))
    seam = np.concatenate(seams) if seams else _NO_SEGS
    return np.concatenate(parts), seam[
        np.linalg.norm(seam[:, 1] - seam[:, 0], axis=1) > 0]


def _spread(first, count) -> tuple:
    """Runs of `count` integers from `first`, end to end, and whose."""
    who = np.repeat(np.arange(len(count)), count)
    step = np.arange(len(who)) - np.repeat(np.cumsum(count) - count, count)
    return who, first[who] + step


def _cells(lo, hi, cell) -> tuple:
    """(whose, key) of every grid cell each box covers."""
    a = np.floor(lo / cell).astype(np.int64)
    n = np.floor(hi / cell).astype(np.int64) - a + 1
    who, k = _spread(np.zeros(len(a), np.int64), n[:, 0] * n[:, 1])
    x = a[who, 0] + k % n[who, 0]
    y = a[who, 1] + k // n[who, 0]
    return who, (x << 32) + y


def _pairs(segs, tris):
    """Which segments and triangles may overlap on the paper, a chunk at a
    time. Triangles go on a grid as coarse as they are large, so none
    covers more than four cells however mixed their sizes."""
    lo, hi = tris[:, :, :2].min(axis=1), tris[:, :, :2].max(axis=1)
    size = np.maximum((hi - lo).max(axis=1), 1e-300)
    span = max(float(np.ptp(segs[:, :, :2], axis=(0, 1)).max()), 1e-300)
    # nothing is gained by cells smaller than this
    level = np.ceil(np.log2(np.maximum(size, span / 4096))).astype(int)
    a, b = segs[:, 0, :2], segs[:, 1, :2]
    length = np.abs(b - a).max(axis=1)
    for lv in np.unique(level):
        cell = 2.0 ** int(lv)
        mine = np.flatnonzero(level == lv)
        who, key = _cells(lo[mine], hi[mine], cell)
        order = np.argsort(key, kind="stable")
        key, who = key[order], mine[who[order]]
        count = np.floor(length / cell).astype(np.int64) + 1
        of, k = _spread(np.zeros(len(segs), np.int64), count)
        t0, t1 = k / count[of], (k + 1) / count[of]
        p = a[of] + (b - a)[of] * t0[:, None]
        q = a[of] + (b - a)[of] * t1[:, None]
        piece, cells = _cells(np.minimum(p, q), np.maximum(p, q), cell)
        seg = of[piece]
        left = np.searchsorted(key, cells, "left")
        n = np.searchsorted(key, cells, "right") - left
        some = n > 0
        seg, left, n = seg[some], left[some], n[some]
        total = np.cumsum(n)
        at = 0
        while at < len(n):
            before = total[at - 1] if at else 0
            to = max(int(np.searchsorted(total, before + _CHUNK, "right")),
                     at + 1)
            run, entry = _spread(left[at:to], n[at:to])
            yield seg[at:to][run], who[entry]
            at = to


def covered(segs, tris, slack: float) -> tuple:
    """The stretches of `segs` that lie behind `tris`, those running
    together joined: (segment, from, to), sorted, as fractions along it.
    A triangle less than `slack` in front of a segment does not hide it:
    those it belongs to lie as near as that."""
    none = np.zeros(0, np.int64), np.zeros(0), np.zeros(0)
    if not len(segs) or not len(tris):
        return none
    e1, e2 = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    area = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    longest = np.maximum(np.abs(e1[:, :2]).max(axis=1),
                         np.abs(e2[:, :2]).max(axis=1))
    # seen edge on, a triangle hides nothing
    solid = np.abs(area) > 1e-9 * longest ** 2
    tris, area = tris[solid], area[solid]
    if not len(tris):
        return none
    tris = np.where((area < 0)[:, None, None], tris[:, ::-1], tris)
    e1, e2 = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    area = np.abs(area)
    # depth over the paper: z = z0 + gx (x - x0) + gy (y - y0)
    gx = (e1[:, 2] * e2[:, 1] - e2[:, 2] * e1[:, 1]) / area
    gy = (e2[:, 2] * e1[:, 0] - e1[:, 2] * e2[:, 0]) / area
    top = tris[:, :, 2].max(axis=1)
    tlo, thi = tris[:, :, :2].min(axis=1), tris[:, :, :2].max(axis=1)
    slo, shi = segs[:, :, :2].min(axis=1), segs[:, :, :2].max(axis=1)
    bottom = segs[:, :, 2].min(axis=1)
    found = []
    for si, ti in _pairs(segs, tris):
        keep = ((top[ti] > bottom[si] + slack)
                & (slo[si] <= thi[ti]).all(axis=1)
                & (shi[si] >= tlo[ti]).all(axis=1))
        si, ti = si[keep], ti[keep]
        if not len(si):
            continue
        a, b, tri = segs[si, 0], segs[si, 1], tris[ti]
        t0, t1 = np.zeros(len(si)), np.ones(len(si))

        def within(fa, fb):
            """Keep to where a value running from fa to fb is above 0."""
            slope = fb - fa
            t = -fa / np.where(slope == 0, 1.0, slope)
            np.maximum(t0, np.where(slope > 0, t, 0.0), out=t0)
            np.minimum(t1, np.where(slope < 0, t, 1.0), out=t1)
            t1[(slope == 0) & (fa <= 0)] = -1.0

        for k in range(3):
            v = tri[:, k, :2]
            w = tri[:, (k + 1) % 3, :2] - v
            within(*(w[:, 0] * (p[:, 1] - v[:, 1])
                     - w[:, 1] * (p[:, 0] - v[:, 0]) for p in (a, b)))
        within(*(tri[:, 0, 2] + gx[ti] * (p[:, 0] - tri[:, 0, 0])
                 + gy[ti] * (p[:, 1] - tri[:, 0, 1]) - p[:, 2] - slack
                 for p in (a, b)))
        real = t1 - t0 > 1e-9
        found.append((si[real], t0[real], t1[real]))
    if not found:
        return none
    seg, t0, t1 = (np.concatenate(c) for c in zip(*found))
    if not len(seg):
        return none
    order = np.lexsort((t0, seg))
    seg, t0, t1 = seg[order], t0[order], t1[order]
    # each segment on a stretch of its own of one long line
    reach = np.maximum.accumulate(2.0 * seg + t1)
    new = np.r_[True, 2.0 * seg[1:] + t0[1:] > reach[:-1] + 1e-7]
    starts = np.flatnonzero(new)
    ends = np.r_[starts[1:] - 1, len(seg) - 1]
    return seg[starts], t0[starts], reach[ends] - 2.0 * seg[starts]


def split(segs, tris, slack: float) -> tuple:
    """`segs` cut into what is seen past `tris` and what is behind them:
    (segment, from, to) of each, sorted along the segments."""
    seg, t0, t1 = covered(segs, tris, slack)
    # what is left between, before and after them
    every = np.arange(len(segs))
    who = np.concatenate([every, seg])
    begin = np.concatenate([np.zeros(len(segs)), t1])
    order = np.lexsort((begin, who))
    who, begin = who[order], begin[order]
    owner = np.concatenate([seg, every])
    end = np.concatenate([t0, np.ones(len(segs))])
    end = end[np.lexsort((end, owner))]
    real = end - begin > 1e-6
    # a hidden edge running up to a corner comes within the slack of it: a
    # crumb of a line, too short to see on the paper
    size = np.linalg.norm((segs[:, 1] - segs[:, 0])[:, :2], axis=1)
    real &= ((end - begin) * size[who] > 20 * slack) | (end - begin > 1 - 1e-6)
    return (who[real], begin[real], end[real]), (seg, t0, t1)


def pieces(segs, part) -> np.ndarray:
    """The stretches of `segs` a `split` names, as (K, 2, 3)."""
    seg, t0, t1 = part
    a, run = segs[seg, 0], segs[seg, 1] - segs[seg, 0]
    return np.stack([a + run * t0[:, None], a + run * t1[:, None]], axis=1)


def split_polylines(polys, tris, slack: float) -> tuple:
    """`split` for polylines, whose pieces stay polylines, so a dash runs
    on round their corners: (seen, behind), each (which polyline, points)."""
    if not polys or not len(tris):
        return list(enumerate(polys)), []
    segs = np.concatenate([np.stack([p[:-1], p[1:]], axis=1) for p in polys])
    owner = np.repeat(np.arange(len(polys)), [len(p) - 1 for p in polys])
    seen, behind = split(segs, tris, slack)
    touched = np.zeros(len(polys), bool)
    touched[owner[behind[0]]] = True
    out = [(i, p) for i, p in enumerate(polys) if not touched[i]]

    def joined(part):
        keep = touched[owner[part[0]]]
        seg, t0, t1 = (c[keep] for c in part)
        runs, last = [], None
        for s, lo, hi, (a, b) in zip(seg.tolist(), t0, t1,
                                     pieces(segs, (seg, t0, t1))):
            if (last is not None and s == last[0] + 1
                    and owner[s] == owner[last[0]]
                    and last[1] > 1 - 1e-6 and lo < 1e-6):
                runs[-1][1].append(b)
            else:
                runs.append((int(owner[s]), [a, b]))
            last = (s, hi)
        return [(i, np.array(run)) for i, run in runs]

    return out + joined(seen), joined(behind)
