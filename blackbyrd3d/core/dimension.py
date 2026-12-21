"""A linear dimension in the model: two points measured along a direction,
drawn with its extension lines, dimension line, arrows and text."""

from __future__ import annotations

import json
import math
import struct

import numpy as np
from OCP.TopoDS import TopoDS_Compound

from . import geometry


DIMENSION_TAG = b"SDIM\x01"

ARROWS = ("arrow", "tick")
# an arrowhead opens 30 degrees, as ISO 129 draws it: half its width is
# its length times tan 15
ARROW_HALF_WIDTH = math.tan(math.radians(15))

# Everything a dimension's look is made of, with what a new one starts from.
# Sizes are in model units; the gaps and overshoots follow the text height
# unless a file says otherwise.
STYLE_DEFAULTS = {
    "text_height": 2.5,
    "arrow_size": 2.5,
    "arrow": "arrow",
    "decimals": 2,
    "trailing_zeros": True,  # 60.00 at two decimals; False says 60
    "suffix": "",
    "text": "",              # empty: the measurement; "<>" stands for it
    "font_family": "sans",
    "length_factor": 1.0,    # what the measured length is multiplied by
    "extension_offset": None,   # gap between a point and its extension line
    "extension_beyond": None,   # how far it runs past the dimension line
    "text_gap": None,        # between the dimension line and the text
    # Rhino's alternate units as it wrote them, with what set them off
    # ("\n" below the line, " " beside it), and the measurement they were
    # worked out for: shown while that is still what it measures.
    "alternate": "",
    "alternate_for": 0.0,
    # Its text reads from the side its normal points to. Without this it
    # reads from above, the front or the right, whichever way that is.
    "from_normal": False,
}


def _unit(v):
    v = np.asarray(v, float)
    n = float(np.linalg.norm(v))
    if not math.isfinite(n) or n < 1e-12:
        raise geometry.GeometryError("Dimension direction is degenerate")
    return v / n


def faces_usual_side(n) -> bool:
    """Whether a normal points up, to the front or to the right: where a
    dimension is read from unless it says otherwise."""
    for ref in ((0., 0., 1.), (0., -1., 0.), (1., 0., 0.)):
        d = float(np.dot(n, ref))
        if abs(d) > 1e-9:
            return d > 0
    return True


def _reading_axes(u, n, from_normal=False):
    """The dimension's direction turned, if need be, so its text reads left
    to right and upright on its plane, and the plane's normal turned to face
    the one looking at it: up for a plan, out of the screen for an
    elevation. `from_normal` leaves the normal, for a view from the other
    side."""
    if not from_normal and not faces_usual_side(n):
        n = -n
    up = np.array([0., 0., 1.]) if abs(n[2]) < 0.999 else np.array([0., 1., 0.])
    right = np.cross(up, n)
    right = right / np.linalg.norm(right)
    if abs(n[2]) >= 0.999:
        right = np.array([1., 0., 0.])
    above = np.cross(n, right)
    angle = math.atan2(float(np.dot(u, above)), float(np.dot(u, right)))
    if angle <= -math.pi / 2 + 1e-9 or angle > math.pi / 2 + 1e-9:
        u = -u
    return u, np.cross(n, u), n


class DimensionShape(TopoDS_Compound):
    """One linear dimension, selectable and drawn as the curves it is made
    of, and rebuilt from what it measures whenever it is edited or moved.

    `p1` and `p2` are the points measured, `at` a point the dimension line
    passes through, `direction` what it measures along (along p1 to p2 for
    an aligned dimension, a fixed axis for a horizontal or vertical one) and
    `normal` the plane it is drawn on.
    """

    def __init__(self, p1, p2, at, direction=None, normal=(0., 0., 1.),
                 **style):
        p1 = np.asarray(p1, float)
        p2 = np.asarray(p2, float)
        if direction is None:
            direction = p2 - p1
        n = _unit(normal)
        u = np.asarray(direction, float)
        u = _unit(u - n * float(np.dot(u, n)))
        self._initialize(p1, p2, np.asarray(at, float), u, n,
                         _style(style))

    def _initialize(self, p1, p2, at, u, n, style):
        self._p1 = tuple(float(v) for v in p1)
        self._p2 = tuple(float(v) for v in p2)
        self._at = tuple(float(v) for v in at)
        self._u = tuple(float(v) for v in u)
        self._n = tuple(float(v) for v in n)
        self._style = dict(style)
        brep = self._build()
        super().__init__()
        self.TShape(brep.TShape())
        self.Location(brep.Location())
        self.Orientation(brep.Orientation())
        self._brep = brep

    @classmethod
    def _from_parts(cls, p1, p2, at, u, n, style):
        out = cls.__new__(cls)
        out._initialize(np.asarray(p1, float), np.asarray(p2, float),
                        np.asarray(at, float), np.asarray(u, float),
                        np.asarray(n, float), style)
        return out

    # --- what it is ---------------------------------------------------------

    @property
    def p1(self):
        return self._p1

    @property
    def p2(self):
        return self._p2

    @property
    def at(self):
        return self._at

    @property
    def direction(self):
        return self._u

    @property
    def normal(self):
        return self._n

    @property
    def style(self) -> dict:
        return dict(self._style)

    def __getattr__(self, name):
        style = self.__dict__.get("_style")
        if style is not None and name in STYLE_DEFAULTS:
            return style[name]
        raise AttributeError(name)

    @property
    def measured(self) -> float:
        """The length it measures, its length factor applied."""
        d = np.subtract(self._p2, self._p1)
        return abs(float(np.dot(d, self._u))) * self._style["length_factor"]

    @property
    def measurement_text(self) -> str:
        value = self.measured
        decimals = int(self._style["decimals"])
        number = f"{value:.{decimals}f}"
        if not self._style["trailing_zeros"] and "." in number:
            number = number.rstrip("0").rstrip(".")
        if number.startswith("-") and float(number) == 0:
            number = number[1:]
        suffix = self._style["suffix"]
        return f"{number} {suffix}" if suffix else number

    @property
    def label(self) -> str:
        """What its text says: the measurement, or what was typed over it,
        where "<>" in what was typed stands for the measurement."""
        typed = self._style["text"]
        said = (typed.replace("<>", self.measurement_text) if typed
                else self.measurement_text)
        alternate = self._style["alternate"]
        if alternate and abs(self.measured - self._style["alternate_for"]) \
                <= 0.5 * 10 ** -int(self._style["decimals"]):
            said += alternate
        return said

    # --- drawing ------------------------------------------------------------

    def sizes(self):
        """(text height, arrow size, extension offset, extension beyond,
        text gap): what it is drawn at, the last three following the text
        height unless set."""
        s = self._style
        h = float(s["text_height"])
        return (h, float(s["arrow_size"]),
                h / 2 if s["extension_offset"] is None
                else float(s["extension_offset"]),
                h / 2 if s["extension_beyond"] is None
                else float(s["extension_beyond"]),
                h * 0.4 if s["text_gap"] is None else float(s["text_gap"]))

    def frame(self):
        """(origin, along, across, normal): the dimension line's start, its
        reading direction, the side its text is on, and its plane's
        normal."""
        u, v, n = _reading_axes(np.asarray(self._u), np.asarray(self._n),
                                self._style["from_normal"])
        return np.asarray(self._at), u, v, n

    def _local(self):
        origin, u, v, _n = self.frame()

        def uv(p):
            d = np.asarray(p) - origin
            return float(np.dot(d, u)), float(np.dot(d, v))
        return uv(self._p1), uv(self._p2)

    def _build(self):
        from .text import text_curves
        origin, u, v, n = self.frame()
        (a_u, a_v), (b_u, b_v) = self._local()
        h, arrow, ext_off, ext_beyond, gap = self.sizes()

        def world(x, y):
            return tuple(origin + u * x + v * y)

        parts = []
        self._lettering = None
        self._heads = []

        def line(p, q):
            if math.dist(p, q) > 1e-12:
                parts.append(geometry.make_line(world(*p), world(*q)))

        for pu, pv in ((a_u, a_v), (b_u, b_v)):
            side = math.copysign(1.0, -pv) if abs(pv) > 1e-12 else 0.0
            if side:
                start = pv + side * ext_off
                if (start - 0.0) * side < 0:
                    line((pu, start), (pu, side * ext_beyond))
        lo, hi = sorted((a_u, b_u))
        tick = self._style["arrow"] == "tick"
        over = ext_beyond if tick else 0.0
        # with arrows the line stops where they start, not at their points
        short = arrow if not tick and hi - lo > 2 * arrow else 0.0
        line((lo - over + short, 0.0), (hi + over - short, 0.0))
        for end, out in ((lo, -1.0), (hi, 1.0)):
            if tick:
                t = arrow / 2
                line((end - t, -t), (end + t, t))
            elif arrow > 0:
                back = end - out * arrow
                w = arrow * ARROW_HALF_WIDTH
                head = geometry.make_polyline(
                    [world(end, 0.0), world(back, w), world(back, -w)],
                    closed=True)
                self._heads.append(head)
                parts.append(head)

        self._linework = geometry.make_compound(list(parts)) if parts             else None
        text = self.label
        if text.strip():
            curves = text_curves(text, h, self._style["font_family"],
                                 alignment="center")
            place = np.eye(4)
            place[:3, 0] = u
            place[:3, 1] = v
            place[:3, 2] = n
            place[:3, 3] = world((lo + hi) / 2, gap)
            if curves:
                lettering = geometry.make_compound(curves)
                (_x0, y0, _), _ = geometry.bbox(lettering)
                shift = np.eye(4)
                shift[1, 3] = max(0.0, -y0)
                lettering = geometry.apply_matrix(lettering, place @ shift)
                self._lettering = lettering
                parts.append(lettering)
        if not parts:
            raise geometry.GeometryError("Dimension has nothing to draw")
        return geometry.make_compound(parts)

    def apart(self):
        """(lines, figures): what it is made of with its figures set apart,
        the lines None when there are none; None when it has no figures or
        they will not fill."""
        lettering = getattr(self, "_lettering", None)
        if lettering is None or self.fill() is None:
            return None
        return self._linework, lettering

    def drawn(self):
        """What a view draws: the lines, and the figures filled as editable
        text is, without their outlines. The shape itself when the figures
        will not fill."""
        fill = self.fill()
        if fill is None:
            return self
        parts = [fill] if self._linework is None else [self._linework, fill]
        return geometry.make_compound(parts)

    def fill(self):
        """Its figures and arrowheads as planar faces, counters left open,
        so they are drawn filled as editable text is. None when there is
        nothing to fill or the outlines do not close into regions."""
        if not hasattr(self, "_fill"):
            self._fill = None
            faces = []
            lettering = getattr(self, "_lettering", None)
            if lettering is not None:
                from . import occ
                wires = []
                explorer = occ.TopExp_Explorer(lettering, occ.WIRE)
                while explorer.More():
                    wires.append(geometry.copy_shape(explorer.Current()))
                    explorer.Next()
                try:
                    faces += geometry.planar_regions(wires)
                except Exception:                          # noqa: BLE001
                    pass
            for head in getattr(self, "_heads", ()):
                try:
                    faces += geometry.planar_regions([head])
                except Exception:                          # noqa: BLE001
                    pass
            self._fill = geometry.make_compound(faces) if faces else None
        return self._fill

    # --- editing ------------------------------------------------------------

    def edited(self, **changes):
        """The same dimension with some of its look changed, or its points:
        p1, p2 and at."""
        unknown = changes.keys() - STYLE_DEFAULTS.keys() - {"p1", "p2", "at"}
        if unknown:
            raise TypeError(
                f"Unknown dimension property: {', '.join(sorted(unknown))}")
        style = dict(self._style)
        style.update({k: v for k, v in changes.items() if k in STYLE_DEFAULTS})
        return self._from_parts(changes.get("p1", self._p1),
                                changes.get("p2", self._p2),
                                changes.get("at", self._at),
                                self._u, self._n, _style(style))

    def read_from(self, toward):
        """The dimension with its text reading from the side `toward`
        points to; itself when it does, or is seen edge on from there."""
        n = np.asarray(self._n)
        lean = float(np.dot(n, _unit(toward)))
        if abs(lean) < 0.1:
            return self
        if lean < 0:
            n = 0.0 - n
        behind = not faces_usual_side(n)
        if behind == self._style["from_normal"] and (lean > 0 or not behind):
            return self
        return self._facing(n, dict(self._style, from_normal=behind))

    def _facing(self, n, style):
        return self._from_parts(self._p1, self._p2, self._at, self._u, n,
                                style)

    def control_points(self) -> list:
        """What F10 shows of it: the two ends of its dimension line, by its
        figures, and the middle between the points it measures, below.
        An end pulls that side's point along the line and carries the line
        with it; the middle moves both points across the line, never along
        it, which is how the extension lines are made longer or shorter."""
        origin, u, _v, _n = self.frame()
        (a_u, _), (b_u, _) = self._local()
        o = np.asarray(origin)
        mid = (np.asarray(self._p1) + np.asarray(self._p2)) / 2
        return [tuple(float(c) for c in o + u * a_u),
                tuple(float(c) for c in o + u * b_u),
                tuple(float(c) for c in mid)]

    def with_control_point(self, index: int, point):
        """The dimension with one of its control_points moved to `point`."""
        if index not in (0, 1, 2):
            raise geometry.GeometryError(
                f"Control point index {index} out of range")
        q = np.asarray(point, float)
        handle = np.asarray(self.control_points()[index])
        p1, p2 = np.asarray(self._p1), np.asarray(self._p2)
        _o, u, v, _n = self.frame()
        if index == 2:
            # across the dimension line only: sideways it would move what
            # is measured rather than how far out it stands
            d = v * float(np.dot(q - handle, v))
            return self.edited(p1=tuple(p1 + d), p2=tuple(p2 + d))
        slide = u * float(np.dot(q - handle, u))
        moved = {"at": tuple(float(c) for c in q)}
        if index == 0:
            moved["p1"] = tuple(p1 + slide)
        else:
            moved["p2"] = tuple(p2 + slide)
        return self.edited(**moved)

    def transformed(self, matrix):
        """Moved, turned or scaled: the points go where the transform takes
        them and the measurement follows. A scale the same every way grows
        the text and arrows with it, as lettering does; one along a single
        direction (Scale1D, Scale2D) only moves the points, so stretching
        the extension lines leaves the ticks and figures as they were."""
        m = np.asarray(matrix, float)
        if m.shape == (3, 4):
            m = np.vstack([m, [0., 0., 0., 1.]])
        a = m[:3, :3]

        def moved(p):
            return a @ np.asarray(p, float) + m[:3, 3]
        u = np.asarray(self._u)
        v = np.cross(np.asarray(self._n), u)
        u2, v2 = a @ u, a @ v
        n2 = np.cross(u2, v2)
        scale = float(np.linalg.norm(v2))
        if not np.isfinite(m).all() or scale < 1e-12 or \
                np.linalg.norm(n2) < 1e-12:
            raise geometry.GeometryError("Dimension transform is degenerate")
        style = dict(self._style)
        uniform = math.isclose(float(np.linalg.norm(u2)), scale,
                               rel_tol=1e-9)
        if uniform and not math.isclose(scale, 1.0, rel_tol=1e-12):
            for key in ("text_height", "arrow_size", "extension_offset",
                        "extension_beyond", "text_gap"):
                if style[key] is not None:
                    style[key] = float(style[key]) * scale
        return self._from_parts(moved(self._p1), moved(self._p2),
                                moved(self._at), _unit(u2), _unit(n2), style)

    def copy(self):
        return self._from_parts(self._p1, self._p2, self._at, self._u,
                                self._n, self._style)

    def snap_points(self):
        origin, u, _v, _n = self.frame()
        (a_u, _), (b_u, _) = self._local()
        ends = [tuple(origin + u * a_u), tuple(origin + u * b_u)]
        return ([(self._p1, "end"), (self._p2, "end")]
                + [(p, "end") for p in ends]
                + [(tuple(origin + u * (a_u + b_u) / 2), "mid")])

    def to_curves(self):
        """Its lines, arrows and lettering as ordinary curves."""
        from . import occ
        out = []
        it = occ.TopoDS_Iterator(self._brep)
        while it.More():
            part = it.Value()
            if part.ShapeType() == occ.COMPOUND:
                inner = occ.TopoDS_Iterator(part)
                while inner.More():
                    out.append(geometry.copy_shape(inner.Value()))
                    inner.Next()
            else:
                out.append(geometry.copy_shape(part))
            it.Next()
        return out

    # --- saving -------------------------------------------------------------

    def _saved_style(self) -> dict:
        # an older release refuses a key it does not know
        return {k: v for k, v in self._style.items()
                if k != "from_normal" or v}

    def to_bytes(self):
        # without alternate units it is written as 0.13.0 wrote it, which
        # refuses a style key it does not know
        style = {k: v for k, v in self._saved_style().items()
                 if k not in ("alternate", "alternate_for")
                 or self._style["alternate"]}
        header = json.dumps(dict(p1=self._p1, p2=self._p2, at=self._at,
                                 u=self._u, n=self._n, style=style),
                            ensure_ascii=False).encode("utf-8")
        return DIMENSION_TAG + struct.pack("<I", len(header)) + header

    @classmethod
    def from_bytes(cls, data):
        start = len(DIMENSION_TAG)
        size, = struct.unpack("<I", data[start:start + 4])
        header = json.loads(data[start + 4:start + 4 + size])
        return cls._from_parts(header["p1"], header["p2"], header["at"],
                               header["u"], header["n"],
                               _style(header.get("style", {})))


RADIAL_TAG = b"SDIM\x02"


def _plane_right(n):
    """The plane's direction that reads to the right, its text's
    baseline."""
    _u, _v, n = _reading_axes(np.array([0., 0., 0.]), np.asarray(n, float))
    if abs(n[2]) >= 0.999:
        return np.array([1., 0., 0.])
    right = np.cross(np.array([0., 0., 1.]), n)
    return right / np.linalg.norm(right)


class RadialDimensionShape(DimensionShape):
    """A radius dimension: an arrow on a circle or arc, a leader out to its
    text and, at the centre, a small cross. DiameterDimensionShape spans
    the whole circle.

    `p1` is the centre, `p2` a point on the circle, which gives the radius,
    and `at` where the text goes; the arrow sits on the circle on the way
    from the centre to `at`."""

    DIAMETER = False
    PREFIX = "R"

    def __init__(self, center, point, at, normal=(0., 0., 1.), **style):
        n = _unit(normal)
        c = np.asarray(center, float)

        def on_plane(p):
            p = np.asarray(p, float)
            return p - n * float(np.dot(p - c, n))
        p = on_plane(point)
        if np.linalg.norm(p - c) < 1e-12:
            raise geometry.GeometryError("Radius dimension has no radius")
        self._initialize(c, p, on_plane(at), _plane_right(n), n,
                         _style(style))

    @property
    def center(self):
        return self._p1

    @property
    def radius(self) -> float:
        c, p, n = (np.asarray(v) for v in (self._p1, self._p2, self._n))
        d = p - c
        return float(np.linalg.norm(d - n * float(np.dot(d, n))))

    @property
    def measured(self) -> float:
        return (self.radius * (2 if self.DIAMETER else 1)
                * self._style["length_factor"])

    @property
    def measurement_text(self) -> str:
        return self.PREFIX + super().measurement_text

    def frame(self):
        u, v, n = _reading_axes(np.asarray(self._u), np.asarray(self._n),
                                self._style["from_normal"])
        return np.asarray(self._at), u, v, n

    def _toward(self):
        """The direction from the centre the arrow lies in: toward the
        text, or toward the point given when the text is on the centre."""
        c, at, n = (np.asarray(v) for v in (self._p1, self._at, self._n))
        for q in (at, np.asarray(self._p2)):
            d = q - c
            d = d - n * float(np.dot(d, n))
            if np.linalg.norm(d) > 1e-9:
                return d / np.linalg.norm(d)
        return np.asarray(self._u)

    def arrow_points(self) -> list:
        """Where it touches the circle: one point, or two across it."""
        c, d, r = np.asarray(self._p1), self._toward(), self.radius
        tips = [c + d * r]
        if self.DIAMETER:
            tips.append(c - d * r)
        return tips

    def _build(self):
        from .text import text_curves
        _o, u, v, n = self.frame()
        c, at = np.asarray(self._p1), np.asarray(self._at)
        d, r = self._toward(), self.radius
        h, arrow, _off, _beyond, gap = self.sizes()
        tick = self._style["arrow"] == "tick"
        parts = []
        self._lettering = None

        def line(p, q):
            if np.linalg.norm(np.subtract(p, q)) > 1e-12:
                parts.append(geometry.make_line(tuple(p), tuple(q)))

        reach = float(np.dot(at - c, d))
        outside = reach > r + 1e-9
        tips = self.arrow_points()
        near = tips[0]
        far = tips[-1] if self.DIAMETER else c
        heads = not tick and arrow > 0
        # with arrows the lines stop where the heads start, not at their
        # points
        if self.DIAMETER:
            inner = arrow if heads and 2 * r > 2 * arrow else 0.0
            line(far + d * inner, near - d * inner)
            if outside:
                line(near, at)
        else:
            if outside:
                start = near + d * (arrow if heads else 0.0)
                if reach > float(np.dot(start - c, d)):
                    line(start, at)
            else:
                line(c, near - d * (arrow if heads and r > arrow else 0.0))
            if arrow > 0:
                m = arrow / 2
                for w in (u, v):
                    line(c - w * m, c + w * m)
        across = np.cross(n, d)
        self._heads = []
        for tip, out in zip(tips, (d, -d)):
            # an arrow points out of the circle from inside it, and in at
            # it from a leader to a radius out past it
            inward = outside and tip is near and not self.DIAMETER
            back = out if inward else -out
            if tick:
                t = arrow / 2
                slash = (out + across) * t / math.sqrt(2)
                line(tip - slash, tip + slash)
            elif arrow > 0:
                b = tip + back * arrow
                w = arrow * ARROW_HALF_WIDTH
                head = geometry.make_polyline(
                    [tuple(tip), tuple(b + across * w), tuple(b - across * w)],
                    closed=True)
                self._heads.append(head)
                parts.append(head)

        text = self.label
        if text.strip():
            curves = text_curves(text, h, self._style["font_family"],
                                 alignment="center")
            if curves:
                lettering = geometry.make_compound(curves)
                (x0, y0, _), (x1, _y1, _) = geometry.bbox(lettering)
                shift = np.eye(4)
                if outside:
                    # a short landing, the text after it at its height, as
                    # Rhino draws it and ISO 129 allows
                    side = 1.0 if float(np.dot(d, u)) >= -1e-9 else -1.0
                    landing = arrow if arrow > 0 else h
                    line(at, at + u * side * landing)
                    origin = at + u * side * (landing + gap)
                    shift[0, 3] = -x0 if side > 0 else -x1
                    shift[1, 3] = -h / 2
                else:
                    # inside the circle the text stands over its line,
                    # along it, never struck through
                    u, v, n = _reading_axes(d, n, True)
                    # clear of the centre's cross and of the arrowhead
                    half = (x1 - x0) / 2
                    lo = 0.0 if self.DIAMETER else half + arrow / 2 + gap
                    hi = r - half - arrow - gap
                    along = max(reach, 0.0)
                    if lo <= hi:
                        along = min(max(along, lo), hi)
                    origin = c + d * along + v * gap
                    shift[1, 3] = max(0.0, -y0)
                place = np.eye(4)
                place[:3, 0] = u
                place[:3, 1] = v
                place[:3, 2] = n
                place[:3, 3] = origin
                lettering = geometry.apply_matrix(lettering, place @ shift)
                self._lettering = lettering
        self._linework = geometry.make_compound(list(parts)) if parts \
            else None
        if self._lettering is not None:
            parts.append(self._lettering)
        if not parts:
            raise geometry.GeometryError("Dimension has nothing to draw")
        return geometry.make_compound(parts)

    def control_points(self) -> list:
        """What F10 shows of it: where the arrow touches the circle, which
        makes the circle larger or smaller, and where the text goes."""
        return [tuple(float(c) for c in self.arrow_points()[0]),
                tuple(float(c) for c in self._at)]

    def with_control_point(self, index: int, point):
        if index not in (0, 1):
            raise geometry.GeometryError(
                f"Control point index {index} out of range")
        q = np.asarray(point, float)
        if index == 1:
            return self.edited(at=tuple(q))
        c, d, n = np.asarray(self._p1), self._toward(), np.asarray(self._n)
        off = q - c
        r = float(np.linalg.norm(off - n * float(np.dot(off, n))))
        if r < 1e-9:
            raise geometry.GeometryError("Radius dimension has no radius")
        return self.edited(p2=tuple(c + d * r))

    def snap_points(self):
        return ([(self._p1, "center"), (self._at, "end")]
                + [(tuple(p), "end") for p in self.arrow_points()])

    def to_bytes(self):
        header = json.dumps(dict(center=self._p1, point=self._p2,
                                 at=self._at, u=self._u, n=self._n,
                                 diameter=self.DIAMETER, style=self._style),
                            ensure_ascii=False).encode("utf-8")
        return RADIAL_TAG + struct.pack("<I", len(header)) + header

    @classmethod
    def from_bytes(cls, data):
        start = len(RADIAL_TAG)
        size, = struct.unpack("<I", data[start:start + 4])
        header = json.loads(data[start + 4:start + 4 + size])
        kind = DiameterDimensionShape if header.get("diameter") \
            else RadialDimensionShape
        return kind._from_parts(header["center"], header["point"],
                                header["at"], header["u"], header["n"],
                                _style(header.get("style", {})))


class DiameterDimensionShape(RadialDimensionShape):
    """A diameter dimension: a line across the circle through its centre,
    an arrow at each side, and its text out where it is put."""

    DIAMETER = True
    PREFIX = "Ø"


ANGULAR_TAG = b"SDIM\x03"


class AngularDimensionShape(DimensionShape):
    """An angle dimension: an arc about the vertex between two rays, arrowed
    at its ends, with extension lines where the arc runs past the rays.

    `p1` is the vertex, `p2` and `p3` a point on each ray, `at` a point the
    arc passes through. The lines through the rays make four angles; the
    one `at` lies in is measured."""

    def __init__(self, vertex, p2, p3, at, normal=None, **style):
        v = np.asarray(vertex, float)
        a, b = np.asarray(p2, float) - v, np.asarray(p3, float) - v
        n = np.cross(a, b) if normal is None else np.asarray(normal, float)
        n = _unit(n)
        self._make(v, *(self._on_plane(p, v, n) for p in (p2, p3, at)), n,
                   _style(style))

    @staticmethod
    def _on_plane(p, origin, n):
        p = np.asarray(p, float)
        return p - n * float(np.dot(p - origin, n))

    def _make(self, vertex, p2, p3, at, n, style):
        self._p3 = tuple(float(c) for c in p3)
        for p in (p2, p3):
            if np.linalg.norm(np.asarray(p) - vertex) < 1e-12:
                raise geometry.GeometryError("Angle dimension ray is "
                                             "degenerate")
        self._initialize(vertex, p2, at, _unit(np.asarray(p3) - vertex), n,
                         style)

    @classmethod
    def _made(cls, vertex, p2, p3, at, n, style):
        out = cls.__new__(cls)
        out._make(np.asarray(vertex, float), np.asarray(p2, float),
                  np.asarray(p3, float), np.asarray(at, float),
                  np.asarray(n, float), style)
        return out

    @property
    def vertex(self):
        return self._p1

    @property
    def p3(self):
        return self._p3

    def _rays(self):
        """(first, second, radius): the two directions the arc runs
        between, counterclockwise about the normal, the side of each ray
        `at` is in, and how far out the arc is."""
        v, n = np.asarray(self._p1), np.asarray(self._n)
        r1 = _unit(np.asarray(self._p2) - v)
        r2 = _unit(np.asarray(self._p3) - v)
        d = np.asarray(self._at) - v
        radius = float(np.linalg.norm(d))
        if radius < 1e-12:
            d = r1 + r2 if np.linalg.norm(r1 + r2) > 1e-9 \
                else np.cross(n, r1)
        best = None
        for e1 in (r1, -r1):
            for e2 in (r2, -r2):
                # at lies between e1 and e2 when it is on e2's side of e1
                # and on e1's side of e2
                s = float(np.dot(np.cross(e1, e2), n))
                if abs(s) < 1e-12:
                    continue
                a, b = (e1, e2) if s > 0 else (e2, e1)
                inside = (float(np.dot(np.cross(a, d), n)) >= -1e-12
                          and float(np.dot(np.cross(d, b), n)) >= -1e-12)
                if inside:
                    best = (a, b)
                    break
            if best:
                break
        if best is None:
            raise geometry.GeometryError("Angle dimension rays are parallel")
        return best[0], best[1], radius

    @property
    def measured(self) -> float:
        """The angle, in degrees."""
        a, b, _r = self._rays()
        return math.degrees(math.acos(max(-1.0, min(1.0,
                                                    float(np.dot(a, b))))))

    @property
    def measurement_text(self) -> str:
        decimals = int(self._style["decimals"])
        number = f"{self.measured:.{decimals}f}"
        if not self._style["trailing_zeros"] and "." in number:
            number = number.rstrip("0").rstrip(".")
        return number + "°"

    def _arc_points(self):
        a, b, r = self._rays()
        v, n = np.asarray(self._p1), np.asarray(self._n)
        half = math.radians(self.measured) / 2
        mid_dir = a * math.cos(half) + np.cross(n, a) * math.sin(half)
        return v + a * r, v + mid_dir * r, v + b * r, a, b, mid_dir, r

    def frame(self):
        start, mid, end, _a, _b, mid_dir, _r = self._arc_points()
        n = np.asarray(self._n)
        u, v, n = _reading_axes(np.cross(n, mid_dir), n,
                                self._style["from_normal"])
        return mid, u, v, n

    def _build(self):
        from .text import text_curves
        h, arrow, ext_off, ext_beyond, gap = self.sizes()
        start, mid, end, a, b, mid_dir, r = self._arc_points()
        vertex, n = np.asarray(self._p1), np.asarray(self._n)
        if r < 1e-9:
            raise geometry.GeometryError("Angle dimension has no arc")
        parts = []
        self._lettering = None

        def line(p, q):
            if np.linalg.norm(np.subtract(p, q)) > 1e-12:
                parts.append(geometry.make_line(tuple(p), tuple(q)))

        tick = self._style["arrow"] == "tick"
        span = math.radians(self.measured)
        # with arrows the arc stops where the heads start, not at their
        # points
        trim = arrow / r if not tick and arrow > 0 and             span * r > 2 * arrow else 0.0

        def on_arc(angle):
            return vertex + r * (a * math.cos(angle)
                                 + np.cross(n, a) * math.sin(angle))
        parts.append(geometry.make_arc_3pt(tuple(on_arc(trim)), tuple(mid),
                                           tuple(on_arc(span - trim))))
        for e, point in ((a, self._p2), (b, self._p3)):
            # the extension line runs out from the end of what is measured,
            # or from the vertex on the far side of it
            reach = float(np.dot(np.asarray(point) - vertex, e))
            begin = max(reach, 0.0) + ext_off
            if r > begin:
                line(vertex + e * begin, vertex + e * (r + ext_beyond))
        self._heads = []
        for tip, inward in ((start, np.cross(n, a)), (end, -np.cross(n, b))):
            if tick:
                t = arrow / 2
                radial = (tip - vertex) / r
                slash = (radial + inward) * t / math.sqrt(2)
                line(tip - slash, tip + slash)
            elif arrow > 0:
                back = tip + inward * arrow
                w = arrow * ARROW_HALF_WIDTH
                radial = (tip - vertex) / r
                head = geometry.make_polyline(
                    [tuple(tip), tuple(back + radial * w),
                     tuple(back - radial * w)], closed=True)
                self._heads.append(head)
                parts.append(head)

        text = self.label
        if text.strip():
            curves = text_curves(text, h, self._style["font_family"],
                                 alignment="center")
            if curves:
                _o, u, v, n_ = self.frame()
                lettering = geometry.make_compound(curves)
                (_x0, y0, _), (_x1, y1, _) = geometry.bbox(lettering)
                place = np.eye(4)
                place[:3, 0] = u
                place[:3, 1] = v
                place[:3, 2] = n_
                shift = np.eye(4)
                if float(np.dot(v, mid_dir)) >= 0:
                    place[:3, 3] = mid + v * gap
                    shift[1, 3] = max(0.0, -y0)
                else:
                    # read the right way up, the text's top faces the arc
                    place[:3, 3] = mid - v * gap
                    shift[1, 3] = -y1
                lettering = geometry.apply_matrix(lettering, place @ shift)
                self._lettering = lettering
        self._linework = geometry.make_compound(list(parts))
        if self._lettering is not None:
            parts.append(self._lettering)
        return geometry.make_compound(parts)

    def edited(self, **changes):
        unknown = (changes.keys() - STYLE_DEFAULTS.keys()
                   - {"p1", "p2", "p3", "at"})
        if unknown:
            raise TypeError(
                f"Unknown dimension property: {', '.join(sorted(unknown))}")
        style = dict(self._style)
        style.update({k: v for k, v in changes.items() if k in STYLE_DEFAULTS})
        return self._made(changes.get("p1", self._p1),
                          changes.get("p2", self._p2),
                          changes.get("p3", self._p3),
                          changes.get("at", self._at), self._n, _style(style))

    def control_points(self) -> list:
        """What F10 shows of it: the middle of its arc, which moves the arc
        in or out or over to another angle, and a point on each ray."""
        _s, mid, *_rest = self._arc_points()
        return [tuple(float(c) for c in mid), self._p2, self._p3]

    def with_control_point(self, index: int, point):
        if index not in (0, 1, 2):
            raise geometry.GeometryError(
                f"Control point index {index} out of range")
        key = ("at", "p2", "p3")[index]
        q = self._on_plane(point, np.asarray(self._p1), np.asarray(self._n))
        return self.edited(**{key: tuple(q)})

    def transformed(self, matrix):
        m = np.asarray(matrix, float)
        if m.shape == (3, 4):
            m = np.vstack([m, [0., 0., 0., 1.]])
        a = m[:3, :3]
        if not np.isfinite(m).all():
            raise geometry.GeometryError("Dimension transform is degenerate")

        def moved(p):
            return a @ np.asarray(p, float) + m[:3, 3]
        n = np.asarray(self._n)
        x = np.cross(n, np.asarray(self._u))
        x2, y2 = a @ x, a @ np.cross(n, x)
        n2 = np.cross(x2, y2)
        if np.linalg.norm(n2) < 1e-12:
            raise geometry.GeometryError("Dimension transform is degenerate")
        style = dict(self._style)
        sx, sy = float(np.linalg.norm(x2)), float(np.linalg.norm(y2))
        if math.isclose(sx, sy, rel_tol=1e-9) and \
                not math.isclose(sx, 1.0, rel_tol=1e-12):
            for key in ("text_height", "arrow_size", "extension_offset",
                        "extension_beyond", "text_gap"):
                if style[key] is not None:
                    style[key] = float(style[key]) * sx
        return self._made(moved(self._p1), moved(self._p2), moved(self._p3),
                          moved(self._at), _unit(n2), style)

    def _facing(self, n, style):
        return self._made(self._p1, self._p2, self._p3, self._at, n, style)

    def copy(self):
        return self._made(self._p1, self._p2, self._p3, self._at, self._n,
                          self._style)

    def snap_points(self):
        start, mid, end, *_rest = self._arc_points()
        return [(self._p1, "center"), (tuple(start), "end"),
                (tuple(end), "end"), (tuple(mid), "mid")]

    def to_bytes(self):
        header = json.dumps(dict(vertex=self._p1, p2=self._p2, p3=self._p3,
                                 at=self._at, n=self._n,
                                 style=self._saved_style()),
                            ensure_ascii=False).encode("utf-8")
        return ANGULAR_TAG + struct.pack("<I", len(header)) + header

    @classmethod
    def from_bytes(cls, data):
        start = len(ANGULAR_TAG)
        size, = struct.unpack("<I", data[start:start + 4])
        header = json.loads(data[start + 4:start + 4 + size])
        return cls._made(header["vertex"], header["p2"], header["p3"],
                         header["at"], header["n"],
                         _style(header.get("style", {})))


def _style(values: dict) -> dict:
    unknown = values.keys() - STYLE_DEFAULTS.keys()
    if unknown:
        raise TypeError(
            f"Unknown dimension property: {', '.join(sorted(unknown))}")
    style = dict(STYLE_DEFAULTS)
    style.update(values)
    for key in ("text_height", "arrow_size", "length_factor"):
        value = float(style[key])
        if not math.isfinite(value) or value < 0 or \
                (key != "arrow_size" and value == 0):
            raise geometry.GeometryError(f"Dimension {key.replace('_', ' ')} "
                                         "must be positive")
        style[key] = value
    style["decimals"] = max(0, min(8, int(style["decimals"])))
    style["suffix"] = str(style["suffix"]).strip()      # set off by a space
    style["text"] = str(style["text"])
    style["alternate"] = str(style["alternate"] or "")
    style["alternate_for"] = float(style["alternate_for"] or 0.0)
    style["from_normal"] = bool(style["from_normal"])
    style["font_family"] = str(style["font_family"] or "sans")
    if style["arrow"] not in ARROWS:
        style["arrow"] = "arrow"
    return style
