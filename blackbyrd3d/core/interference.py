"""Whether two solids run into each other, read off cells filled from their
display meshes. A boolean cut of two turned B-spline parts took up to a
second a pair; this takes a millisecond, quick enough to ask while a part
is dragged."""

from __future__ import annotations

import numpy as np

CELLS = 96                  # along a part's longest side
MOST = 2_000_000            # cells in one part at the most
POINTS = 60_000             # cells a part is tested by at the most
BRICK = 8


class Cells:
    """The cells a solid fills, in the frame of its mesh. `core` leaves out
    those on its skin, so two parts that only touch share none: a point of
    one found in the core of the other is a way into it."""

    def __init__(self, vertices: np.ndarray, triangles: np.ndarray):
        vertices = np.asarray(vertices, float)
        lo, hi = vertices.min(axis=0), vertices.max(axis=0)
        ext = np.maximum(hi - lo, 1e-9)
        cell = min(ext.max() / CELLS,
                   max(ext.min() / 4, ext.max() / (4 * CELLS)))
        cell = max(cell, (float(np.prod(ext)) / MOST) ** (1 / 3))
        n = np.maximum(np.ceil(ext / cell).astype(int), 1)
        self.cell, self.n = cell, n
        self.lo = lo - (n * cell - ext) / 2
        filled = _fill(vertices, np.asarray(triangles, np.int64),
                       self.lo, cell, n)
        p = np.pad(filled, 1)
        self.core = (filled & p[:-2, 1:-1, 1:-1] & p[2:, 1:-1, 1:-1]
                     & p[1:-1, :-2, 1:-1] & p[1:-1, 2:, 1:-1]
                     & p[1:-1, 1:-1, :-2] & p[1:-1, 1:-1, 2:])
        self.hi = self.lo + n * cell
        at = np.argwhere(filled)
        if len(at) > POINTS:
            at = at[np.linspace(0, len(at) - 1, POINTS).astype(int)]
        self.points = self.lo + (at + 0.5) * cell
        # bricks of BRICK cells: a pair tests only the points of those
        # that reach into the other's box
        brick = at // BRICK
        key, self.brick_of = np.unique(
            brick @ np.array([1 << 40, 1 << 20, 1]), return_inverse=True)
        self.brick_of = self.brick_of.ravel()
        corner = np.stack([key >> 40, (key >> 20) & 0xFFFFF, key & 0xFFFFF],
                          axis=1)
        self.middles = self.lo + (corner + 0.5) * BRICK * cell
        self.reach = 0.5 * np.sqrt(3) * BRICK * cell

    def into(self, other: "Cells", m: np.ndarray, zone=None) -> np.ndarray:
        """The points of this one, moved by `m` into the frame of `other`,
        that lie in its core; none of those in the box `zone`."""
        rot, shift = m[:3, :3].T, m[:3, 3]
        c = self.middles @ rot + shift
        near = np.all((c + self.reach >= other.lo)
                      & (c - self.reach <= other.hi), axis=1)
        if not near.any():
            return self.points[:0]
        p = self.points[near[self.brick_of]]
        if zone is not None:
            p = p[~np.all((p >= zone[0]) & (p <= zone[1]), axis=1)]
        at = np.floor((p @ rot + shift - other.lo) / other.cell).astype(
            np.int64)
        ok = ((at[:, 0] >= 0) & (at[:, 0] < other.n[0])
              & (at[:, 1] >= 0) & (at[:, 1] < other.n[1])
              & (at[:, 2] >= 0) & (at[:, 2] < other.n[2]))
        p, at = p[ok], at[ok]
        return p[other.core[at[:, 0], at[:, 1], at[:, 2]]]


def _fill(vertices, triangles, lo, cell, n) -> np.ndarray:
    """Cells whose middle is inside the mesh: up each column, inside after
    an odd number of crossings. The columns are nudged off the round
    numbers so that none runs down an edge two triangles share."""
    x0 = lo[0] + (0.5 + 1.37e-4) * cell
    y0 = lo[1] + (0.5 + 0.71e-4) * cell
    flips = np.zeros(n[0] * n[1] * (n[2] + 1), np.int64)
    for part in np.array_split(triangles,
                               max(1, len(triangles) // 200_000)):
        t = vertices[part]
        i0 = np.maximum(np.ceil((t[:, :, 0].min(1) - x0) / cell), 0)
        i1 = np.minimum(np.floor((t[:, :, 0].max(1) - x0) / cell), n[0] - 1)
        j0 = np.maximum(np.ceil((t[:, :, 1].min(1) - y0) / cell), 0)
        j1 = np.minimum(np.floor((t[:, :, 1].max(1) - y0) / cell), n[1] - 1)
        ni = (i1 - i0 + 1).astype(np.int64)
        nj = (j1 - j0 + 1).astype(np.int64)
        keep = (ni > 0) & (nj > 0)
        t, i0, j0, ni, nj = t[keep], i0[keep], j0[keep], ni[keep], nj[keep]
        count = ni * nj
        if not count.sum():
            continue
        k = np.repeat(np.arange(len(t)), count)
        step = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count,
                                                  count)
        ii = i0.astype(np.int64)[k] + step // nj[k]
        jj = j0.astype(np.int64)[k] + step % nj[k]
        px, py = x0 + ii * cell, y0 + jj * cell
        a, b, c = t[k, 0], t[k, 1], t[k, 2]
        d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) \
            + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
        flat = np.abs(d) < 1e-300
        d = np.where(flat, 1.0, d)
        l1 = ((b[:, 1] - c[:, 1]) * (px - c[:, 0])
              + (c[:, 0] - b[:, 0]) * (py - c[:, 1])) / d
        l2 = ((c[:, 1] - a[:, 1]) * (px - c[:, 0])
              + (a[:, 0] - c[:, 0]) * (py - c[:, 1])) / d
        l3 = 1 - l1 - l2
        inside = ~flat & (l1 >= 0) & (l2 >= 0) & (l3 >= 0)
        z = l1 * a[:, 2] + l2 * b[:, 2] + l3 * c[:, 2]
        kz = np.clip(np.ceil((z - lo[2]) / cell - 0.5), 0, n[2]).astype(
            np.int64)
        at = (ii * n[1] + jj) * (n[2] + 1) + kz
        flips += np.bincount(at[inside], minlength=len(flips))
    flips = flips.reshape(n[0], n[1], n[2] + 1)
    return (np.cumsum(flips, axis=2)[:, :, :n[2]] & 1).astype(bool)
