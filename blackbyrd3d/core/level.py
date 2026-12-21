"""A level mark (Kote) in the model: a point whose height is written
beside a symbol, in plan as a quartered circle on a cross, in an elevation
or section as a triangle standing on its point under a line."""

from __future__ import annotations

import functools
import json
import math
import struct
import threading

import numpy as np
from OCP.TopoDS import TopoDS_Compound

from . import geometry


LEVEL_TAG = b"SLVL\x01"

KINDS = ("plan", "side")
PLAN_SYMBOLS = ("quarters", "cross")
SIDE_SYMBOLS = ("half", "filled", "open")
LEVEL_UNITS = ("m", "cm", "mm", "model")
SEPARATORS = (".", ",")

STYLE_DEFAULTS = {
    "kind": "plan",
    "plan_symbol": "quarters",
    "side_symbol": "half",
    "text_height": 1.0,     # its size: the symbol grows with it
    "unit": "m",
    "decimals": 2,
    "separator": ".",
    "suffix": "",           # after the height on its line, as OKFF
    "second_line": "",      # the line below, as +2.60 OKRD
    "reference": 0.0,       # the height that reads ±0, in model units
    "model_units": "mm",    # what a model unit is, to write the height in m
    "font_family": "sans",
}

_UP = np.array([0., 0., 1.])


def _unit(v, fallback):
    v = np.asarray(v, float)
    n = float(np.linalg.norm(v))
    if not math.isfinite(n) or n < 1e-9:
        return np.asarray(fallback, float)
    return v / n


def _across(u, up):
    """`u` square to `up` and made a unit vector: a level reads level."""
    u = np.asarray(u, float)
    u = u - up * float(np.dot(u, up))
    fallback = np.array([1., 0., 0.]) if abs(up[0]) < 0.9 \
        else np.array([0., 1., 0.])
    return _unit(u, fallback - up * float(np.dot(fallback, up)))


class LevelShape(TopoDS_Compound):
    """One level mark, selectable, drawn as the curves and fills it is made
    of, and rebuilt whenever it is moved or edited so its figure always
    says how high its point stands above `reference`.

    `point` is the point marked and `direction` the way its text reads. A
    plan mark lies on the floor and writes the point's z. A side mark
    stands in the plane through `direction` and `up` and writes how far
    the point is along `up`: z in an elevation, where up is up, and y in a
    section drawn flat on the Top plane, where the drawing's up is y.
    """

    def __init__(self, point, direction=(1., 0., 0.), up=(0., 0., 1.),
                 **style):
        self._initialize(np.asarray(point, float), direction, up,
                         _style(style))

    def _initialize(self, point, u, up, style):
        up = _unit(up, _UP)
        u = _across(u, _UP if style["kind"] == "plan" else up)
        self._point = tuple(float(v) for v in point)
        self._u = tuple(float(v) for v in u)
        self._up = tuple(float(v) for v in up)
        self._style = dict(style)
        brep = self._build()
        super().__init__()
        self.TShape(brep.TShape())
        self.Location(brep.Location())
        self.Orientation(brep.Orientation())
        self._brep = brep

    @classmethod
    def _from_parts(cls, point, u, up, style):
        out = cls.__new__(cls)
        out._initialize(np.asarray(point, float), u, up, style)
        return out

    # --- what it is ---------------------------------------------------------

    @property
    def point(self):
        return self._point

    @property
    def direction(self):
        return self._u

    @property
    def up(self):
        """The way a side mark measures: z, or y in a flat section."""
        return self._up

    @property
    def style(self) -> dict:
        return dict(self._style)

    def __getattr__(self, name):
        style = self.__dict__.get("_style")
        if style is not None and name in STYLE_DEFAULTS:
            return style[name]
        raise AttributeError(name)

    @property
    def symbol(self) -> str:
        s = self._style
        return s["plan_symbol"] if s["kind"] == "plan" else s["side_symbol"]

    @property
    def symbol_extent(self) -> float:
        """The symbol's size as drawn, following the text height: the
        circle's radius in plan, the triangle's height at the side."""
        h = float(self._style["text_height"])
        return h if self._style["kind"] == "plan" else 0.9 * h

    @property
    def height(self) -> float:
        """How high the point stands above the reference, in the unit the
        mark is written in."""
        s = self._style
        along = _UP if s["kind"] == "plan" else np.asarray(self._up)
        value = float(np.dot(self._point, along)) - s["reference"]
        if s["unit"] == "model":
            return value
        from ..utils.units import convert
        return convert(value, s["model_units"], s["unit"])

    @property
    def height_text(self) -> str:
        """The height as written: signed, ±0 at the reference."""
        s = self._style
        decimals = int(s["decimals"])
        from decimal import ROUND_HALF_UP, Decimal
        # half up, as a drawing rounds: 280.5 reads 281, not the even 280
        exact = Decimal(repr(abs(self.height)))
        number = str(exact.quantize(Decimal(1).scaleb(-decimals),
                                    rounding=ROUND_HALF_UP))
        if float(number) == 0:
            sign = "±"
        else:
            sign = "+" if self.height > 0 else "-"
        if s["separator"] == ",":
            number = number.replace(".", ",")
        return sign + number

    @property
    def label(self) -> str:
        suffix = self._style["suffix"]
        return f"{self.height_text} {suffix}" if suffix else self.height_text

    # --- drawing ------------------------------------------------------------

    def frame(self):
        """(origin, along, up, normal): the point, the reading direction,
        up on the mark, and the side it is seen from."""
        u = np.asarray(self._u)
        if self._style["kind"] == "plan":
            n = _UP.copy()
        else:
            n = np.cross(u, np.asarray(self._up))
        return np.asarray(self._point), u, np.cross(n, u), n

    def _build(self):
        """The mark's lines, letters and fills, each letter and the symbol
        put in place from one shared copy, so a thousand marks build and
        draw about as fast as the ten digits they are written with."""
        origin, u, v, n = self.frame()
        place = np.eye(4)
        place[:3, 0], place[:3, 1], place[:3, 2] = u, v, n
        place[:3, 3] = origin
        h = float(self._style["text_height"])
        font = self._style["font_family"]
        gap = h * 0.4

        def world(x, y):
            return tuple(origin + u * x + v * y)

        lines, segments, letters, fills = [], [], [], []
        self._texts = []
        self._pieces = []          # (shared part's key, where it is put)

        def line(p, q):
            if math.dist(p, q) > 1e-12:
                a, b = world(*p), world(*q)
                lines.append(geometry.make_line(a, b))
                segments.append((a, b))

        def write(text, x, y, below=False):
            """`text` starting at x, its baseline at y, or its top at y
            when it hangs below. Its right end."""
            laid = _layout(text, h, font) if text.strip() else None
            if laid is None:
                return x
            glyphs, (x0, _y0, x1, y1) = laid
            at = place @ _shift(x - min(0.0, x0), y - (y1 if below else 0.0))
            for char, offset in glyphs:
                outlines, faces, _box = _glyph(char, h, font)
                m = at @ _shift(offset, 0.0)
                letters.append(_moved(outlines, m))
                fills.extend(_moved(face, m) for face in faces)
                self._pieces.append((("glyph", char, h, font), m))
            self._texts.append((text, at))
            return x + (x1 - min(0.0, x0))

        second = self._style["second_line"]
        size = self.symbol_extent
        kind, symbol = self._style["kind"], self.symbol
        if kind == "plan":
            r = size
            start = r + 2 * gap
            end = max(write(self.label, start, gap),
                      write(second, start, -gap, below=True))
            line((-1.4 * r, 0.0), (max(end, start) + gap, 0.0))
        else:
            t = size
            w = t / math.sqrt(3)
            start = w + gap
            end = max(write(self.label, start, t + gap),
                      write(second, start, t - gap, below=True))
            line((-w, t), (max(end, start) + gap, t))
        outline, faces = _symbol(kind, symbol, size)
        symbol_lines = _moved(outline, place)
        self._symbol_fill = [_moved(face, place) for face in faces]
        self._pieces.append((("symbol", kind, symbol, size), place))
        self._segments = segments

        self._linework = geometry.make_compound(lines + [symbol_lines])
        self._lettering = geometry.make_compound(letters) if letters else None
        filled = self._symbol_fill + fills
        self._fill = geometry.make_compound(filled) if filled else None
        return geometry.make_compound(lines + [symbol_lines] + letters)

    def apart(self):
        """(lines, figures), or None when it has no figures."""
        if self._lettering is None or self._fill is None:
            return None
        return self._linework, self._lettering

    def drawn(self):
        """What a view draws: the lines, the symbol's filled parts and the
        figures filled as editable text is."""
        if self._fill is None:
            return self
        return geometry.make_compound([self._linework, self._fill])

    def fill(self):
        """The filled parts of its symbol and its figures as planar faces,
        counters left open. None when there is nothing to fill."""
        return self._fill

    def display_mesh(self):
        """What a view draws, put together from the meshes of its shared
        letters and symbol rather than meshed afresh."""
        from .tessellate import _CURVATURE, DisplayMesh
        verts, normals, tris, segs = [], [], [], []
        count = 0
        for key, m in self._pieces:
            pv, pn, pt, ps = _part_mesh(key)
            turn, at = m[:3, :3], m[:3, 3]
            if len(pt):
                verts.append(pv @ turn.T + at)
                normals.append(pn @ turn.T)
                tris.append(pt + count)
                count += len(pv)
            if len(ps):
                segs.append(ps @ turn.T + at)
        if self._segments:
            segs.append(np.asarray(self._segments, float))
        segments = np.concatenate(segs) if segs else np.zeros((0, 2, 3))
        mesh = DisplayMesh()
        mesh.place(vertices=np.concatenate(verts) if verts else None,
                   edge_segments=segments)
        if verts:
            mesh.normals = np.concatenate(normals).astype(np.float32)
            mesh.triangles = np.concatenate(tris).astype(np.uint32)
            mesh.curvature = np.zeros(count, np.float32)
            mesh.has_curvature = _CURVATURE
            mesh.face_of_triangle = np.zeros(len(mesh.triangles), np.int32)
        mesh.edge_of_segment = np.arange(len(segments), dtype=np.int32)
        return mesh

    # --- editing ------------------------------------------------------------

    def edited(self, **changes):
        """The same mark with some of its look changed, or its point."""
        unknown = changes.keys() - STYLE_DEFAULTS.keys() - {"point"}
        if unknown:
            raise TypeError(
                f"Unknown level property: {', '.join(sorted(unknown))}")
        style = dict(self._style)
        style.update({k: v for k, v in changes.items() if k in STYLE_DEFAULTS})
        return self._from_parts(changes.get("point", self._point), self._u,
                                self._up,
                                _style(style))

    def control_points(self) -> list:
        """The point it marks: dragged, the figure follows its height."""
        return [self._point]

    def with_control_point(self, index: int, point):
        if index != 0:
            raise geometry.GeometryError(
                f"Control point index {index} out of range")
        return self.edited(point=tuple(float(c) for c in point))

    def transformed(self, matrix):
        """Moved, turned or scaled: its point goes where the transform takes
        it and the figure says the new height. It stays upright, and a scale
        the same every way grows its text with it."""
        m = np.asarray(matrix, float)
        if m.shape == (3, 4):
            m = np.vstack([m, [0., 0., 0., 1.]])
        if not np.isfinite(m).all():
            raise geometry.GeometryError("Level transform is degenerate")
        a = m[:3, :3]
        point = a @ np.asarray(self._point) + m[:3, 3]
        u2 = a @ np.asarray(self._u)
        up2 = a @ np.asarray(self._up)
        style = dict(self._style)
        scale = abs(float(np.linalg.det(a))) ** (1 / 3)
        uniform = np.allclose(a @ a.T, np.eye(3) * scale ** 2, atol=1e-9)
        if uniform and scale > 1e-12 \
                and not math.isclose(scale, 1.0, rel_tol=1e-12):
            style["text_height"] = float(style["text_height"]) * scale
        return self._from_parts(point, u2, up2, style)

    def copy(self):
        return self._from_parts(self._point, self._u, self._up, self._style)

    def snap_points(self):
        return [(self._point, "end")]

    def cast(self):
        """(curves, hatches, texts): the mark taken apart into ordinary
        objects, its lines as curves, its filled symbol parts as solid
        hatches and its writing as editable text. The height is written in
        as it reads now and no longer follows the point."""
        from .hatch import HatchShape
        from .text_object import TextShape
        curves = [geometry.copy_shape(part)
                  for part in _children(self._linework)]
        _o, u, _v, _n = self.frame()
        hatches = [HatchShape(face, "solid", xdir=tuple(u))
                   for face in self._symbol_fill]
        texts = [geometry.apply_matrix(
                     TextShape(text, float(self._style["text_height"]),
                               self._style["font_family"]), place)
                 for text, place in self._texts]
        return curves, hatches, texts

    def to_curves(self):
        """Its lines and lettering as ordinary curves; the symbol's fills
        are left out, its outline is among the lines."""
        out = []
        for part in (self._linework, self._lettering):
            if part is None:
                continue
            for edge_or_wire in _children(part):
                out.append(geometry.copy_shape(edge_or_wire))
        return out

    # --- saving -------------------------------------------------------------

    def to_bytes(self):
        header = json.dumps(dict(point=self._point, u=self._u, up=self._up,
                                 style=self._style),
                            ensure_ascii=False).encode("utf-8")
        return LEVEL_TAG + struct.pack("<I", len(header)) + header

    @classmethod
    def from_bytes(cls, data):
        start = len(LEVEL_TAG)
        size, = struct.unpack("<I", data[start:start + 4])
        header = json.loads(data[start + 4:start + 4 + size])
        style = dict(header.get("style", {}))
        style.pop("symbol_size", None)
        return cls._from_parts(header["point"], header["u"],
                               header.get("up", (0., 0., 1.)), _style(style))


def _children(compound):
    from . import occ
    out = []
    it = occ.TopoDS_Iterator(compound)
    while it.More():
        part = it.Value()
        if part.ShapeType() == occ.COMPOUND:
            out += _children(part)
        else:
            out.append(part)
        it.Next()
    return out


def _shift(x, y):
    m = np.eye(4)
    m[0, 3], m[1, 3] = x, y
    return m


def _moved(shape, matrix):
    """`shape` put where `matrix` says, sharing its geometry."""
    from OCP.TopLoc import TopLoc_Location
    from OCP.gp import gp_Trsf
    m = matrix
    trsf = gp_Trsf()
    trsf.SetValues(m[0, 0], m[0, 1], m[0, 2], m[0, 3],
                   m[1, 0], m[1, 1], m[1, 2], m[1, 3],
                   m[2, 0], m[2, 1], m[2, 2], m[2, 3])
    return shape.Moved(TopLoc_Location(trsf))


@functools.lru_cache(maxsize=4096)
def _glyph(char, height, font):
    """One letter on the origin, its baseline on x: (outlines, filled
    faces, (x0, y0, x1, y1)), or None for one without outlines."""
    from .text import text_curves
    try:
        curves = text_curves(char, height, font)
    except geometry.GeometryError:
        return None
    outlines = geometry.make_compound(curves)
    try:
        faces = tuple(geometry.planar_regions(curves))
    except Exception:                                      # noqa: BLE001
        faces = ()
    (x0, y0, _), (x1, y1, _) = geometry.bbox(outlines)
    return outlines, faces, (x0, y0, x1, y1)


@functools.lru_cache(maxsize=4096)
def _layout(text, height, font):
    """Where each letter of a line of `text` starts, as the font sets
    it, and the box round all of them; None when none has outlines."""
    from .text import cap_height_ratio, text_advance
    scale = height / cap_height_ratio(font)
    glyphs, box = [], None
    for i, char in enumerate(text):
        glyph = _glyph(char, height, font)
        if glyph is None:
            continue
        offset = text_advance(text[:i], font) * scale
        glyphs.append((char, offset))
        x0, y0, x1, y1 = glyph[2]
        here = (x0 + offset, y0, x1 + offset, y1)
        box = here if box is None else (
            min(box[0], here[0]), min(box[1], here[1]),
            max(box[2], here[2]), max(box[3], here[3]))
    return (tuple(glyphs), box) if glyphs else None


@functools.lru_cache(maxsize=256)
def _symbol(kind, symbol, size):
    """A mark's symbol on the origin, the line its text stands on left
    out: (its lines as one compound, its filled faces)."""
    def world(x, y):
        return (x, y, 0.0)

    lines, faces = [], []

    def fill(outline):
        try:
            faces.extend(geometry.planar_regions([outline]))
        except Exception:                                  # noqa: BLE001
            pass

    if kind == "plan":
        r = size
        lines.append(geometry.make_line((0.0, -1.4 * r, 0.0),
                                        (0.0, 1.4 * r, 0.0)))
        lines.append(geometry.make_circle((0.0, 0.0, 0.0), r,
                                          normal=(0.0, 0.0, 1.0)))
        if symbol == "quarters":
            for a in (math.pi / 2, 3 * math.pi / 2):
                fill(_sector(world, r, a))
    else:
        t = size
        w = t / math.sqrt(3)
        outline = geometry.make_polyline(
            [(0.0, 0.0, 0.0), (-w, t, 0.0), (w, t, 0.0)], closed=True)
        lines.append(outline)
        if symbol == "filled":
            fill(outline)
        elif symbol == "half":
            fill(geometry.make_polyline(
                [(0.0, 0.0, 0.0), (0.0, t, 0.0), (w, t, 0.0)], closed=True))
    return geometry.make_compound(lines), tuple(faces)


_PART_LOCK = threading.Lock()


@functools.lru_cache(maxsize=4096)
def _part_mesh(key):
    """A shared letter's or symbol's (vertices, normals, triangles,
    segments), meshed once on its own origin. Its fills are drawn without
    their outlines, as a hatch is; a letter with no fill shows its
    outlines instead."""
    from .tessellate import tessellate
    with _PART_LOCK:
        if key[0] == "glyph":
            outlines, faces, _box = _glyph(*key[1:])
            lines = None if faces else outlines
        else:
            lines, faces = _symbol(*key[1:])
        empty = np.zeros((0, 3))
        verts, normals, tris = empty, empty, np.zeros((0, 3), np.int64)
        if faces:
            filled = tessellate(geometry.make_compound(list(faces)))
            verts = np.asarray(filled.vertices, float)
            normals = np.asarray(filled.normals, float)
            tris = np.asarray(filled.triangles, np.int64)
        segs = np.zeros((0, 2, 3))
        if lines is not None:
            segs = np.asarray(tessellate(lines).edge_segments,
                              float).reshape(-1, 2, 3)
        return verts, normals, tris, segs


def _sector(world, r, start):
    """A closed quarter of the circle of radius r round the mark's point,
    from angle `start` on, as a wire."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
    from . import occ
    c = world(0.0, 0.0)
    a = world(r * math.cos(start), r * math.sin(start))
    mid = start + math.pi / 4
    m = world(r * math.cos(mid), r * math.sin(mid))
    end = start + math.pi / 2
    b = world(r * math.cos(end), r * math.sin(end))
    wire = BRepBuilderAPI_MakeWire()
    for edge in (geometry.make_line(c, a), geometry.make_arc_3pt(a, m, b),
                 geometry.make_line(b, c)):
        wire.Add(occ.TopoDS.Edge_s(edge))
    return wire.Wire()


def default_style(units: str) -> dict:
    """A new mark's look in a drawing in `units`: size 1 in its unit."""
    return {"text_height": 1.0,
            "model_units": units}


def _style(values: dict) -> dict:
    unknown = values.keys() - STYLE_DEFAULTS.keys()
    if unknown:
        raise TypeError(
            f"Unknown level property: {', '.join(sorted(unknown))}")
    style = dict(STYLE_DEFAULTS)
    style.update(values)
    height = float(style["text_height"])
    if not math.isfinite(height) or height <= 0:
        raise geometry.GeometryError("Level text height must be positive")
    style["text_height"] = height
    reference = float(style["reference"])
    if not math.isfinite(reference):
        raise geometry.GeometryError("Level reference must be a number")
    style["reference"] = reference
    style["decimals"] = max(0, min(3, int(style["decimals"])))
    for key, allowed in (("kind", KINDS), ("plan_symbol", PLAN_SYMBOLS),
                         ("side_symbol", SIDE_SYMBOLS),
                         ("unit", LEVEL_UNITS), ("separator", SEPARATORS)):
        if style[key] not in allowed:
            style[key] = STYLE_DEFAULTS[key]
    from ..utils.units import TO_MM
    if style["model_units"] not in TO_MM:
        style["model_units"] = "mm"
    style["suffix"] = str(style["suffix"]).strip()
    style["second_line"] = str(style["second_line"])
    style["font_family"] = str(style["font_family"] or "sans")
    return style


def sync_units(scene, factor: float | None = None) -> int:
    """Make every level mark in `scene` read in the drawing's unit, so its
    figure always matches the model: after the unit is switched (`factor`
    when the model was scaled with it, which scales the reference too) and
    after a file is read. How many marks changed."""
    changed = 0
    for obj in scene.all():
        shape = obj.shape
        if not isinstance(shape, LevelShape):
            continue
        if shape.model_units == scene.units and not factor:
            continue
        reference = shape.reference * factor if factor else shape.reference
        scene.replace_shape(obj.id, shape.edited(model_units=scene.units,
                                                 reference=reference))
        changed += 1
    return changed
