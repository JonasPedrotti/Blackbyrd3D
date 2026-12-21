"""Places along a curve where a control point can be added.

A span runs from one knot to the next: on a polyline from corner to corner.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import geometry as g

SAMPLES = 32
SAMPLES_IN_ALL = 8000


@dataclass(frozen=True)
class Place:
    spline: int
    u: float
    point: tuple
    before: float       # along the curve from the span's start
    after: float        # and on to its end


class CurvePlaces:
    def __init__(self, shape):
        self.shape = shape
        self.splines = g._splines_of(shape)
        self.spans = [(k, bs.Knot(i), bs.Knot(i + 1))
                      for k, bs in enumerate(self.splines)
                      for i in range(1, bs.NbKnots())]
        n = max(2, min(SAMPLES, SAMPLES_IN_ALL // max(len(self.spans), 1)))
        self.params = np.array([np.linspace(a, b, n + 1)
                                for _k, a, b in self.spans])
        self.points = np.array(
            [[g.pnt_tuple(self.splines[k].Value(float(u))) for u in row]
             for (k, _a, _b), row in zip(self.spans, self.params)], float)

    def under(self, project, px, py):
        """(pixels away, span, parameter) of the curve nearest a pixel, or
        None. `project` turns (N, 3) points into (x, y, depth)."""
        s, n = self.params.shape
        scr = np.asarray(project(self.points.reshape(-1, 3))).reshape(s, n, 3)
        a, b = scr[:, :-1], scr[:, 1:]
        ab = b[..., :2] - a[..., :2]
        to = np.array([px, py]) - a[..., :2]
        length2 = (ab ** 2).sum(axis=-1)
        t = np.clip((to * ab).sum(axis=-1)
                    / np.where(length2 > 0, length2, 1.0), 0.0, 1.0)
        gap = np.hypot(*np.moveaxis(to - t[..., None] * ab, -1, 0))
        gap[(a[..., 2] <= 0) | (b[..., 2] <= 0)] = np.inf
        i, j = np.unravel_index(int(np.argmin(gap)), gap.shape)
        if not np.isfinite(gap[i, j]):
            return None
        u0, u1 = self.params[i, j], self.params[i, j + 1]
        return float(gap[i, j]), int(i), float(u0 + t[i, j] * (u1 - u0))

    def on(self, point):
        """(span, parameter) of a point lying on the curve, else None."""
        k, u = g._nearest_place_on(self.splines, point)
        at = g.pnt_tuple(self.splines[k].Value(u))
        if np.linalg.norm(np.subtract(at, point)) > g.tol():
            return None
        for i, (spline, a, b) in enumerate(self.spans):
            if spline == k and a <= u <= b:
                return i, u
        return None

    def _measure(self, span):
        from OCP.GCPnts import GCPnts_AbscissaPoint
        from OCP.GeomAdaptor import GeomAdaptor_Curve
        k, a, b = self.spans[span]
        ad = GeomAdaptor_Curve(self.splines[k])
        return ad, a, b, GCPnts_AbscissaPoint.Length_s(ad, a, b)

    def place(self, span, u) -> Place | None:
        """The place at `u`, or None on top of a knot already there."""
        from OCP.GCPnts import GCPnts_AbscissaPoint
        ad, a, _b, whole = self._measure(span)
        before = GCPnts_AbscissaPoint.Length_s(ad, a, u) if u > a else 0.0
        if min(before, whole - before) <= g.tol():
            return None
        k = self.spans[span][0]
        return Place(k, u, g.pnt_tuple(self.splines[k].Value(u)),
                     before, whole - before)

    def along(self, span, distance) -> Place | None:
        """The place `distance` along the span from its start."""
        from OCP.GCPnts import GCPnts_AbscissaPoint
        ad, a, _b, whole = self._measure(span)
        if not g.tol() < distance < whole - g.tol():
            return None
        found = GCPnts_AbscissaPoint(ad, distance, a)
        return self.place(span, found.Parameter()) if found.IsDone() else None

    def middle(self, span) -> Place | None:
        return self.along(span, self._measure(span)[3] / 2.0)


def add_point(shape, place: Place) -> tuple:
    """(the curve with a control point added at `place`, its index). The
    curve keeps its form; of the points that are new, the one nearest the
    place is the one meant."""
    old = np.asarray(g.get_control_points(shape), float)
    out = g.insert_knot_at(shape, place.spline, place.u)
    new = np.asarray(g.get_control_points(out), float)
    if len(new) <= len(old):
        raise g.GeometryError("No control point can be added there")
    gap = np.linalg.norm(new - place.point, axis=1)
    kept = np.array([np.linalg.norm(old - p, axis=1).min() <= g.tol()
                     for p in new])
    if not kept.all():
        gap[kept] = np.inf
    return out, int(np.argmin(gap))
