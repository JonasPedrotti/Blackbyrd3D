"""Hatches and text written as the objects Rhino makes of them.

rhino3dm cannot make either: a Text has no constructor and a Hatch has
no way to take its boundary. Every rhino3dm object decodes from the bytes
openNURBS writes it as, though, so they are written here in that layout
(ON_Hatch::Write, ON_Text::Write) and decoded into objects the model can
hold.

A chunk is a type code, an 8 byte length and the body; a code with the
CRC bit ends the body with a CRC32 of the bytes written straight into it,
chunks nested inside left out. The hatch pattern table rhino3dm cannot
write either, so the patterns Rhino has no system pattern for are set
into the written file afterwards (`write_pattern_table`).
"""

from __future__ import annotations

import base64
import math
import struct
import uuid
import zlib

import numpy as np
import rhino3dm as r3

from ..core import geometry, occ
from .rhino_hatch import SOLID_INDEX, SYSTEM_PATTERNS, system_pattern

CRC = 0x8000
ANONYMOUS = 0x40008000
CLASS = 0x00027FFA
CLASS_UUID = 0x0002FFFB
CLASS_DATA = 0x0002FFFC
CLASS_END = 0x80027FFF
PATTERN_TABLE = 0x10000022
PATTERN_RECORD = 0x20008077
END_OF_TABLE = 0xFFFFFFFF
END_OF_FILE = 0x00007FFF

# ON_DimStyle::Default, which every Rhino knows by this id
DEFAULT_STYLE = uuid.UUID("25b90869-0022-4e04-b498-98b4175f65fd")
_TEXT_CLASS = bytes.fromhex("49633757a962164ab411a46bcd544790")
_PATTERN_CLASS = bytes.fromhex("917c4e06f6353447a44679ff7cd659e1")
_TEMPLATE = r3.Hatch().Encode()
_HATCH_CLASS = base64.b64decode(_TEMPLATE["data"])[24:40]

# ON::AnnotationType::Text
_TEXT_TYPE = 9
# ON::TextHorizontalAlignment and ON::TextVerticalAlignment as text here
# stands on its origin; None is the first baseline, Rhino's BottomOfTop
HORIZONTAL = {"left": 0, "center": 1, "right": 2}
VERTICAL = {"top": 0, None: 2, "middle": 3, "bottom": 5}
_GENERIC_FONTS = {"sans": "Arial", "sans-serif": "Arial",
                  "serif": "Times New Roman", "mono": "Courier New",
                  "monospace": "Courier New"}


class Nested(bytes):
    """A chunk inside another, which its CRC leaves out."""


def chunk(tcode: int, *parts: bytes) -> Nested:
    body = b"".join(parts)
    if tcode & CRC:
        direct = b"".join(p for p in parts if not isinstance(p, Nested))
        body += struct.pack("<I", zlib.crc32(direct))
    return Nested(struct.pack("<Iq", tcode, len(body)) + body)


def anonymous(minor: int, *parts: bytes) -> Nested:
    """BeginWrite3dmAnonymousChunk: version 1.minor, then the parts."""
    return chunk(ANONYMOUS, struct.pack("<ii", 1, minor), *parts)


def doubles(*values) -> bytes:
    return struct.pack(f"<{len(values)}d", *(float(v) for v in values))


def integer(value: int) -> bytes:
    return struct.pack("<i", int(value))


def boolean(value: bool) -> bytes:
    return b"\x01" if value else b"\x00"


def wstring(text: str) -> bytes:
    """An ON_wString: its UTF-16 length with the null, then the text."""
    if not text:
        return struct.pack("<I", 0)
    raw = text.encode("utf-16-le") + b"\x00\x00"
    return struct.pack("<I", len(raw) // 2) + raw


def plane_bytes(origin, x, y) -> bytes:
    o, x, y = (np.asarray(v, float) for v in (origin, x, y))
    z = np.cross(x, y)
    return doubles(*o, *x, *y, *z, *z, -float(np.dot(z, o)))


def obj(class_id: bytes, *parts: bytes) -> Nested:
    """WriteObject: the class, its data and the end mark."""
    return chunk(CLASS, chunk(CLASS_UUID, class_id),
                 chunk(CLASS_DATA, *parts),
                 Nested(struct.pack("<Iq", CLASS_END, 0)))


def decoded(blob: bytes):
    return r3.CommonObject.Decode(dict(
        _TEMPLATE, data=base64.b64encode(blob).decode("ascii")))


def encoded(geo) -> Nested:
    return Nested(base64.b64decode(geo.Encode()["data"]))


# ------------------------------------------------------------------ frames

def plane_of(frame) -> tuple:
    """(origin, x, y) of a 4x4 frame, square and of unit length, the way
    Rhino keeps a plane."""
    frame = np.asarray(frame, float)
    x, y = frame[:3, 0], frame[:3, 1]
    x = x / (np.linalg.norm(x) or 1.0)
    y = y - np.dot(y, x) * x
    y = y / (np.linalg.norm(y) or 1.0)
    return frame[:3, 3].copy(), x, y


def to_plane_xform(origin, x, y) -> r3.Transform:
    plane = r3.Plane(r3.Point3d(*origin), r3.Vector3d(*x), r3.Vector3d(*y))
    return r3.Transform.PlaneToPlane(plane, r3.Plane.WorldXY())


# ------------------------------------------------------------------- hatch

def _nurbs(bs) -> r3.NurbsCurve | None:
    from .rhino import _occ_knots_to_rhino
    n = bs.NbPoles()
    nc = r3.NurbsCurve(3, True, bs.Degree() + 1, n)
    for i in range(n):
        p, w = bs.Pole(i + 1), bs.Weight(i + 1)
        nc.Points[i] = r3.Point4d(p.X() * w, p.Y() * w, p.Z() * w, w)
    knots = _occ_knots_to_rhino(
        [bs.Knot(i + 1) for i in range(bs.NbKnots())],
        [bs.Multiplicity(i + 1) for i in range(bs.NbKnots())])
    if len(knots) != len(nc.Knots):
        return None
    for i, k in enumerate(knots):
        nc.Knots[i] = k
    return nc


def loop_curve(wire, onto: r3.Transform):
    """A boundary of a hatch as the flat curve Rhino keeps it as, in the
    hatch's plane, or None."""
    pieces = []
    for _edge, bs in geometry._wire_runs(wire):
        nc = _nurbs(bs)
        if nc is None:
            return None
        nc.Transform(onto)
        nc.ChangeDimension(2)
        pieces.append(nc)
    if not pieces:
        return None
    if len(pieces) == 1:
        return pieces[0]
    poly = r3.PolyCurve()
    for piece in pieces:
        if not poly.Append(piece):
            return None
    return poly


def hatch_loops(face, onto: r3.Transform) -> list | None:
    """[(0 outer or 1 inner, curve)] for a hatch's region, or None."""
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_WIRE
    from OCP.TopExp import TopExp_Explorer
    outer = BRepTools.OuterWire_s(face)
    loops = []
    exp = TopExp_Explorer(face, TopAbs_WIRE)
    while exp.More():
        wire = occ.to_wire(exp.Current())
        curve = loop_curve(wire, onto)
        if curve is None:
            return None
        loops.append((0 if wire.IsSame(outer) else 1, curve))
        exp.Next()
    loops.sort(key=lambda loop: loop[0])
    return loops if loops and loops[0][0] == 0 else None


def hatch_object(face, frame, index: int, scale: float, rotation: float):
    """A Rhino hatch filling `face`, its pattern laid in `frame` (base
    point at the frame's origin), or None when its boundary cannot be
    written."""
    origin, x, y = plane_of(frame)
    loops = hatch_loops(face, to_plane_xform(origin, x, y))
    if not loops:
        return None
    parts = [b"\x12", plane_bytes(origin, x, y), doubles(scale, rotation),
             integer(index), integer(len(loops))]
    for kind, curve in loops:
        parts += [b"\x11", integer(kind), encoded(curve)]
    parts.append(doubles(0.0, 0.0))
    geo = decoded(obj(_HATCH_CLASS, *parts))
    return geo if isinstance(geo, r3.Hatch) else None


class Patterns:
    """The pattern each hatch is written with: one of Rhino's own by its
    system index, or one of the file's table, numbered as it is added."""

    def __init__(self):
        self.table = []          # HatchPattern, in table order

    def index_and_scale(self, shape) -> tuple:
        """(pattern index, pattern scale) for a HatchShape."""
        from ..core.hatch_patterns import BUILTIN, same_pattern
        if shape.solid:
            return SOLID_INDEX, 1.0
        pattern = shape.definition or BUILTIN.get(shape.pattern)
        if pattern is None:
            pattern = BUILTIN["lines"]
        for index in SYSTEM_PATTERNS:
            system = system_pattern(index)
            if same_pattern(pattern, system):
                return index, shape.spacing / system.row_spacing
        for index, known in enumerate(self.table):
            if known.key == pattern.key:
                break
        else:
            index = len(self.table)
            self.table.append(pattern)
        return index, shape.spacing / pattern.row_spacing


def _pattern_record(index: int, pattern) -> Nested:
    """A hatch pattern table record (ON_HatchPattern::Write, version 6)."""
    attributes = anonymous(
        0, struct.pack("<I", 0x0D),                 # id, index and name
        uuid.uuid5(uuid.NAMESPACE_URL,
                   "blackbyrd3d/hatch/" + pattern.name).bytes_le,
        integer(index), wstring(pattern.name))
    lines = [anonymous(0, doubles(math.radians(ln.angle)),
                       doubles(*ln.origin), doubles(*ln.offset),
                       integer(len(ln.dashes)), doubles(*ln.dashes))
             for ln in pattern.lines]
    body = anonymous(0, attributes, integer(1), wstring(pattern.description),
                     chunk(ANONYMOUS, integer(len(lines)), *lines))
    return chunk(PATTERN_RECORD, obj(_PATTERN_CLASS, body))


def write_pattern_table(path: str, patterns: list) -> None:
    """Set `patterns` into the hatch pattern table of a written .3dm,
    numbered in order, and the file's length into its end mark."""
    if not patterns:
        return
    with open(path, "rb") as fh:
        data = fh.read()
    at = 32
    while at + 12 <= len(data):
        tcode, value = struct.unpack_from("<Iq", data, at)
        if tcode == PATTERN_TABLE:
            break
        at += 12 if tcode & 0x80000000 else 12 + value
    else:
        raise IOError("The written file has no hatch pattern table")
    records = b"".join(_pattern_record(i, p) for i, p in enumerate(patterns))
    table = chunk(PATTERN_TABLE, records,
                  Nested(struct.pack("<Iq", END_OF_TABLE, 0)))
    data = data[:at] + table + data[at + 12 + value:]
    end = len(data) - 20
    if struct.unpack_from("<Iq", data, end)[0] != END_OF_FILE:
        raise IOError("The written file does not end as a .3dm does")
    data = data[:end + 12] + struct.pack("<q", len(data))
    with open(path, "wb") as fh:
        fh.write(data)


# -------------------------------------------------------------------- text

def font_name(family: str) -> str:
    return _GENERIC_FONTS.get(str(family).strip().lower(), family) or "Arial"


def _rtf_escaped(line: str) -> str:
    out = []
    for ch in line:
        code = ord(ch)
        if ch in "\\{}":
            out.append("\\" + ch)
        elif code < 128:
            out.append(ch)
        else:
            for unit in struct.unpack(f"<{len(ch.encode('utf-16-le')) // 2}h",
                                      ch.encode("utf-16-le")):
                out.append(f"\\u{unit}?")
    return "".join(out)


def rich_text(text: str, font: str, bold: bool, italic: bool) -> str:
    """The text as the RTF Rhino keeps it in, line by line."""
    look = "\\f0" + ("\\b" if bold else "") + ("\\i" if italic else "")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    body = "{\\par}".join("{" + look + " " + _rtf_escaped(line) + "}"
                          for line in lines)
    return ("{\\rtf1\\deff0{\\fonttbl{\\f0 " + _rtf_escaped(font) + ";}}"
            + body + "}")


def _style_body(blob: bytes) -> tuple:
    """(start, end) of the body of the dimension style's own chunk, CRC
    aside, in an encoded style."""
    at = 12                                   # into the class chunk
    while True:
        tcode, value = struct.unpack_from("<Iq", blob, at)
        if tcode == CLASS_DATA:
            tcode, value = struct.unpack_from("<Iq", blob, at + 12)
            if tcode != ANONYMOUS:
                raise ValueError("not a dimension style")
            return at + 24, at + 24 + value - 4
        at += 12 + value


def _nested_spans(blob: bytes, start: int, end: int) -> list:
    """The chunks written inside a dimension style's body, found by their
    type code and checked by the body's CRC, which leaves them out."""
    spans, at = [], start
    while at + 12 <= end:
        tcode, value = struct.unpack_from("<Iq", blob, at)
        if tcode & 0xFFFFFFF0 == ANONYMOUS and 0 < value <= end - at - 12:
            spans.append((at, at + 12 + value))
            at += 12 + value
        else:
            at += 1
    if _direct_crc(blob, start, end, spans) != \
            struct.unpack_from("<I", blob, end)[0]:
        raise ValueError("the dimension style is not laid out as expected")
    return spans


def _direct_crc(blob, start, end, spans) -> int:
    direct, at = [], start
    for lo, hi in spans:
        direct.append(blob[at:lo])
        at = hi
    direct.append(blob[at:end])
    return zlib.crc32(b"".join(direct))


# Where ON_DimStyle::Write puts the values rhino3dm has no word for: from
# the end of the component attributes, after seven doubles and three
# ints, the angle and length resolutions; before the scale chunk, the
# arrows, followed by three ids, five ints, two doubles, three bools and
# two more ints; from the end of the body, the text justification, then
# six more alignments and orientations, a bool, five ints, a bool and
# three ints.
_AFTER_ATTRIBUTES = {"angle_resolution": 68, "length_resolution": 72}
_BEFORE_SCALE = {"arrow_1": 107, "arrow_2": 103}
_FROM_END = {"horizontal": 70, "vertical": 74}


def patched_style(blob: bytes, values: dict) -> bytes:
    """An encoded dimension style with the ints in `values` set."""
    blob = bytearray(blob)
    start, end = _style_body(blob)
    spans = _nested_spans(blob, start, end)
    for name, value in values.items():
        if name in _FROM_END:
            at = end - _FROM_END[name]
        elif name in _BEFORE_SCALE:
            at = spans[1][0] - _BEFORE_SCALE[name]
        else:
            at = spans[0][1] + _AFTER_ATTRIBUTES[name]
        struct.pack_into("<I", blob, at, int(value))
    struct.pack_into("<I", blob, end, _direct_crc(blob, start, end, spans))
    return bytes(blob)


# rhino3dm's style property, and the field that says it is the text's own
_PROPERTY_FIELDS = {
    "TextHeight": "TextHeight", "Font": "Font", "DrawTextMask": "DrawMask",
    "ArrowLength": "ArrowSize", "ExtensionLineOffset": "ExtensionLineOffset",
    "ExtensionLineExtension": "ExtensionLineExtension",
    "TextGap": "TextGap", "LengthFactor": "LengthFactor",
}
_VALUE_FIELDS = {
    "horizontal": "TextHorizontalAlignment",
    "vertical": "TextVerticalAlignment",
    "length_resolution": "LengthResolution",
    "angle_resolution": "AngleResolution",
    "arrow_1": "ArrowType1", "arrow_2": "ArrowType2",
}


class Looks:
    """How each text or dimension sets itself apart from Rhino's Default
    style, as Rhino keeps one whose height, font or justification is its
    own: an override style riding on the object. A style of their own in
    the file's table would not do, as an object decoded alone loses any
    style its file does not know."""

    def __init__(self):
        self.blobs = {}

    def override(self, properties: dict, values: dict) -> Nested:
        key = (tuple(sorted((k, str(v)) for k, v in properties.items())),
               tuple(sorted(values.items())))
        if key not in self.blobs:
            field = r3.DimensionStyle.Field
            style = r3.DimensionStyle()
            style.ParentId = DEFAULT_STYLE
            for name, value in properties.items():
                setattr(style, name, value)
                style.SetFieldOverride(getattr(field, _PROPERTY_FIELDS[name]))
            for name in values:
                style.SetFieldOverride(getattr(field, _VALUE_FIELDS[name]))
            self.blobs[key] = Nested(patched_style(
                base64.b64decode(style.Encode()["data"]), values))
        return self.blobs[key]

    def text(self, font: str, height: float, horizontal: int, vertical: int,
             mask: bool) -> Nested:
        return self.override(
            {"TextHeight": float(height), "Font": r3.Font(font),
             "DrawTextMask": bool(mask)},
            {"horizontal": horizontal, "vertical": vertical})


def text_object(frame, horizontal: int, vertical: int, rich: str,
                override: bytes):
    """A Rhino text saying `rich` on `frame`, in Rhino's Default style
    with `override` (an encoded override style) set over it."""
    origin, x, y = plane_of(frame)
    content = anonymous(0, wstring(rich), plane_bytes((0, 0, 0), (1, 0, 0),
                                                      (0, 1, 0)),
                        doubles(0.0, 0.0),
                        struct.pack("<II", horizontal, vertical),
                        doubles(1.0), boolean(False))
    annotation = anonymous(
        4, content, DEFAULT_STYLE.bytes_le, plane_bytes(origin, x, y),
        struct.pack("<I", _TEXT_TYPE),
        anonymous(1, boolean(True), Nested(override)),
        doubles(1.0, 0.0), boolean(True))
    geo = decoded(obj(_TEXT_CLASS, anonymous(0, annotation)))
    return geo if isinstance(geo, r3.Text) else None


def text_of(shape, looks: Looks):
    """A TextShape as a Rhino text, or None."""
    if not shape.text.strip():
        return None
    font = font_name(shape.font_family)
    style = str(shape.font_style or "").lower()
    bold, italic = "bold" in style, ("italic" in style or "oblique" in style)
    horizontal = HORIZONTAL.get(shape.alignment, 0)
    vertical = VERTICAL.get(shape.vertical, VERTICAL[None])
    override = looks.text(font, shape.height, horizontal, vertical,
                          shape.background)
    return text_object(shape.frame, horizontal, vertical,
                       rich_text(shape.text, font, bold, italic), override)


# ------------------------------------------------------------------ curves

_ARC_CLASS = uuid.UUID("CF33BE2A-09B4-11d4-BFFB-0010830122F0").bytes_le


def arc_curve(center, normal, start, tangent, end, closed: bool):
    """A Rhino arc (a circle when `closed`) from `start` round `center`,
    setting off along `tangent`, to `end`."""
    c, n, s, e = (np.asarray(v, float) for v in (center, normal, start, end))
    radius = float(np.linalg.norm(s - c))
    x = (s - c) / radius
    n = n / np.linalg.norm(n)
    y = np.cross(n, x)
    if np.dot(tangent, y) < 0:
        n, y = -n, -y
    if closed:
        sweep = 2 * math.pi
    else:
        d = e - c
        sweep = math.atan2(np.dot(d, y), np.dot(d, x)) % (2 * math.pi)
        if sweep < 1e-12:
            sweep = 2 * math.pi
    points = [c + radius * (math.cos(a) * x + math.sin(a) * y)
              for a in (0.0, 0.5 * math.pi, math.pi)]
    blob = obj(_ARC_CLASS, b"\x10", plane_bytes(c, x, y), doubles(radius),
               *(doubles(*p) for p in points), doubles(0.0, sweep),
               doubles(0.0, sweep), integer(3))
    geo = decoded(blob)
    return geo if isinstance(geo, r3.ArcCurve) else None


def _segment(edge, bs):
    """("points", [p, ...]) for a straight run or ("curve", curve) for one
    edge of a curve, walked as `bs` runs."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_CurveType as T
    from OCP.gp import gp_Pnt, gp_Vec
    kind = BRepAdaptor_Curve(edge).GetType()
    start, end = bs.StartPoint(), bs.EndPoint()
    if kind == T.GeomAbs_Line or (bs.Degree() == 1 and not bs.IsRational()):
        return "points", [(p.X(), p.Y(), p.Z()) for p in
                          (bs.Pole(i + 1) for i in range(bs.NbPoles()))]
    if kind == T.GeomAbs_Circle:
        circ = BRepAdaptor_Curve(edge).Circle()
        at, tangent = gp_Pnt(), gp_Vec()
        bs.D1(bs.FirstParameter(), at, tangent)
        c, n = circ.Location(), circ.Axis().Direction()
        arc = arc_curve((c.X(), c.Y(), c.Z()), (n.X(), n.Y(), n.Z()),
                        (start.X(), start.Y(), start.Z()),
                        (tangent.X(), tangent.Y(), tangent.Z()),
                        (end.X(), end.Y(), end.Z()), bs.IsClosed())
        if arc is not None:
            return "curve", arc
    return "curve", _nurbs(bs)


def _polyline(points):
    pts = [r3.Point3d(*p) for p in points]
    if len(pts) == 2:
        return r3.LineCurve(*pts)
    return r3.PolylineCurve(pts)


def curve_of(wire):
    """One Rhino curve for a run of edges: a line, a polyline, an arc or
    circle, a NURBS curve, or a polycurve of them; None if it fails."""
    pieces = []
    for edge, bs in geometry._wire_runs(wire):
        kind, value = _segment(edge, bs)
        if value is None:
            return None
        if kind == "points" and pieces and pieces[-1][0] == "points":
            pieces[-1][1].extend(value[1:])
        else:
            pieces.append((kind, list(value) if kind == "points" else value))
    curves = [_polyline(v) if k == "points" else v for k, v in pieces]
    if len(curves) == 1:
        return curves[0]
    poly = r3.PolyCurve()
    for curve in curves:
        if not poly.Append(curve):
            return None
    return poly


def curves_of(shape) -> list | None:
    """A curve object's wires and loose edges as Rhino curves, or None."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_WIRE
    from OCP.TopExp import TopExp_Explorer
    out = []
    exp = TopExp_Explorer(shape, TopAbs_WIRE)
    while exp.More():
        out.append(curve_of(exp.Current()))
        exp.Next()
    exp = TopExp_Explorer(shape, TopAbs_EDGE, TopAbs_WIRE)
    while exp.More():
        out.append(curve_of(_as_wire(exp.Current())))
        exp.Next()
    if not out or any(c is None for c in out):
        return None
    return out


def _as_wire(edge):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
    return BRepBuilderAPI_MakeWire(occ.to_edge(edge)).Wire()


# -------------------------------------------------------------- dimensions

_LINEAR_CLASS = uuid.UUID("E550882B-F44D-4154-A1EF-6E50CBBBF543").bytes_le
_ANGULAR_CLASS = uuid.UUID("D417786B-F6CD-4F12-9E1F-063F414DBEB6").bytes_le
_RADIAL_CLASS = uuid.UUID("FC749C2F-4C00-41FD-9840-26D94F047AD3").bytes_le
# ON::AnnotationType
_ALIGNED, _ANGULAR, _DIAMETER, _RADIUS, _ROTATED = 1, 2, 3, 4, 5
# ON_Arrowhead::arrow_type
_ARROWS = {"arrow": 2, "tick": 4}
_UNSET = -1.23432101234321e+308


def _annotation(kind: int, origin, x, y, rich: str, override: bytes,
                minor: int = 4) -> Nested:
    content = anonymous(0, wstring(rich), plane_bytes((0, 0, 0), (1, 0, 0),
                                                      (0, 1, 0)),
                        doubles(0.0, 0.0), struct.pack("<II", 0, 0),
                        doubles(1.0), boolean(False))
    return anonymous(
        minor, content, DEFAULT_STYLE.bytes_le, plane_bytes(origin, x, y),
        struct.pack("<I", kind), anonymous(1, boolean(True), Nested(override)),
        doubles(1.0, 0.0), boolean(True))


def _dimension(annotation: Nested, user_text: str) -> Nested:
    return anonymous(1, annotation, wstring(user_text), doubles(0.0),
                     boolean(True), doubles(_UNSET, _UNSET), boolean(False),
                     boolean(False), integer(0), bytes(16), doubles(1.0),
                     integer(0))


def _dimension_look(shape, looks: Looks, angular: bool) -> Nested:
    h, arrow, offset, beyond, gap = shape.sizes()
    kind = _ARROWS.get(shape.style["arrow"], 2)
    decimals = int(shape.style["decimals"])
    return looks.override(
        {"TextHeight": h, "Font": r3.Font(font_name(shape.font_family)),
         "ArrowLength": arrow, "ExtensionLineOffset": offset,
         "ExtensionLineExtension": beyond, "TextGap": gap,
         "LengthFactor": float(shape.style["length_factor"])},
        {"arrow_1": kind, "arrow_2": kind,
         ("angle_resolution" if angular else "length_resolution"): decimals})


def _user_text(shape) -> str:
    typed = shape.style["text"]
    if typed:
        return typed
    suffix = shape.style["suffix"]
    return "<> " + suffix if suffix else "<>"


def _flat(p, origin, x, y) -> tuple:
    d = np.asarray(p, float) - origin
    return float(np.dot(d, x)), float(np.dot(d, y))


def dimension_of(shape, looks: Looks):
    """A model dimension as Rhino's own: linear, radius, diameter or
    angle; None for anything else."""
    from ..core.dimension import (AngularDimensionShape, DimensionShape,
                                  RadialDimensionShape)
    n = np.asarray(shape.normal, float)
    rich = rich_text(shape.label, font_name(shape.font_family), False, False)
    if isinstance(shape, AngularDimensionShape):
        v = np.asarray(shape.vertex, float)
        first, second = shape._rays()[:2]
        x = np.asarray(first, float)
        y = np.cross(n, x)
        vec2 = (float(np.dot(second, x)), float(np.dot(second, y)))
        reach = [max(0.0, float(np.dot(np.asarray(p, float) - v, ray)))
                 for p, ray in ((shape.p2, first), (shape.p3, second))]
        body = anonymous(0, _dimension(
            _annotation(_ANGULAR, v, x, y, rich,
                        _dimension_look(shape, looks, True)),
            _user_text(shape)), doubles(1.0, 0.0), doubles(*vec2),
            doubles(*reach), doubles(*_flat(shape.at, v, x, y)))
        return _decoded_dimension(_ANGULAR_CLASS, body)
    if isinstance(shape, RadialDimensionShape):
        c = np.asarray(shape.center, float)
        x = np.asarray(shape.p2, float) - c
        x = x - n * float(np.dot(x, n))
        x /= np.linalg.norm(x)
        y = np.cross(n, x)
        kind = _DIAMETER if shape.DIAMETER else _RADIUS
        body = anonymous(0, _dimension(
            _annotation(kind, c, x, y, rich,
                        _dimension_look(shape, looks, False)),
            _user_text(shape)), doubles(shape.radius, 0.0),
            doubles(*_flat(shape.at, c, x, y)))
        return _decoded_dimension(_RADIAL_CLASS, body)
    if type(shape) is DimensionShape:
        o = np.asarray(shape.p1, float)
        x = np.asarray(shape.direction, float)
        y = np.cross(n, x)
        along = np.asarray(shape.p2, float) - o
        aligned = np.linalg.norm(np.cross(along, x)) <= \
            1e-9 * max(1.0, np.linalg.norm(along))
        body = anonymous(0, _dimension(
            _annotation(_ALIGNED if aligned else _ROTATED, o, x, y, rich,
                        _dimension_look(shape, looks, False)),
            _user_text(shape)), doubles(*_flat(shape.p2, o, x, y)),
            doubles(*_flat(shape.at, o, x, y)))
        return _decoded_dimension(_LINEAR_CLASS, body)
    return None


def _decoded_dimension(class_id: bytes, body: Nested):
    geo = decoded(obj(class_id, body))
    return geo if isinstance(geo, r3.Dimension) else None


# --------------------------------------------------------- clipping planes

_CLIPPING_CLASS = uuid.UUID("DBC5A584-CE3F-4170-98A8-497069CA5C36").bytes_le
# where ON_Viewport::Write puts the viewport's id: after its version, four
# ints, a point, five vectors, six doubles and six ints
_VIEWPORT_ID_AT = 1 + 16 + 144 + 48 + 24

STANDARD_VIEWS = {"top": ("Top", (0, 0, -1), (0, 1, 0)),
                  "front": ("Front", (0, 1, 0), (0, 0, 1)),
                  "right": ("Right", (-1, 0, 0), (0, 0, 1)),
                  "perspective": ("Perspective", (1, 1, -1), (0, 0, 1))}


def _viewport_with_id(viewport, viewport_id: uuid.UUID):
    """The viewport with its id set, which rhino3dm leaves nil: Rhino
    knows a clipping plane's views by it."""
    data = viewport.Encode()
    blob = bytearray(base64.b64decode(data["data"]))
    at = 12
    while True:
        tcode, value = struct.unpack_from("<Iq", blob, at)
        if tcode == CLASS_DATA:
            break
        at += 12 + value
    start, end = at + 12, at + 12 + value - 4
    if zlib.crc32(bytes(blob[start:end])) != \
            struct.unpack_from("<I", blob, end)[0]:
        raise ValueError("the viewport is not laid out as expected")
    blob[start + _VIEWPORT_ID_AT:start + _VIEWPORT_ID_AT + 16] = \
        viewport_id.bytes_le
    struct.pack_into("<I", blob, end, zlib.crc32(bytes(blob[start:end])))
    out = r3.ViewportInfo.Decode(dict(
        data, data=base64.b64encode(bytes(blob)).decode("ascii")))
    if out is None or uuid.UUID(str(out.Id)) != viewport_id:
        raise ValueError("the viewport id did not stick")
    return out


def standard_views(model: r3.File3dm, lo, hi) -> dict:
    """Rhino's Top, Front, Right and Perspective views, looking at the
    box from `lo` to `hi`, written to the model: {pane key: viewport id}."""
    box = r3.BoundingBox(r3.Point3d(*lo), r3.Point3d(*hi))
    ids = {}
    for key, (name, direction, up) in STANDARD_VIEWS.items():
        vp = (r3.ViewportInfo.DefaultPerspective() if key == "perspective"
              else r3.ViewportInfo.DefaultTop())
        if key != "perspective":
            vp.ChangeToParallelProjection(True)
        vp.SetCameraDirection(r3.Vector3d(*direction))
        vp.SetCameraUp(r3.Vector3d(*up))
        vp.DollyExtents(box, 1.1)
        ids[key] = uuid.uuid4()
        view = r3.ViewInfo()
        view.Name = name
        view.Viewport = _viewport_with_id(vp, ids[key])
        model.Views.Add(view)
    return ids


def clipping_object(face, setting: dict, view_ids: dict,
                    object_id: uuid.UUID):
    """A Rhino clipping plane on the rectangle `face`, cutting the side
    the face's normal points to, in the views `setting` names."""
    corners = np.array(geometry.vertex_points(face), float)
    normal = np.asarray(geometry.face_normal(face), float)
    z = -normal / np.linalg.norm(normal)          # Rhino's: the kept side
    a, b = (np.asarray(q, float) for q in
            geometry.vertex_points(geometry.edges_of(face)[0])[:2])
    x = b - a
    x = x - z * float(np.dot(x, z))
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    o = corners[0]
    flat = np.array([(np.dot(c - o, x), np.dot(c - o, y)) for c in corners])
    (x0, y0), (x1, y1) = flat.min(axis=0), flat.max(axis=0)
    plane = plane_bytes(o, x, y)
    surface = chunk(ANONYMOUS, b"\x11", plane, doubles(x0, x1),
                    doubles(y0, y1), doubles(x0, x1), doubles(y0, y1))
    from ..core.clipping import chosen
    views = [vid for key, vid in view_ids.items() if chosen(setting, key)]
    first = views[0].bytes_le if views else bytes(16)
    clipping = anonymous(
        5, first, object_id.bytes_le, plane,
        boolean(setting.get("enabled", True)),
        anonymous(0, integer(len(views)), *(v.bytes_le for v in views)),
        doubles(0.0), boolean(False), b"\x00")
    geo = decoded(obj(_CLIPPING_CLASS, anonymous(0, surface, clipping)))
    return geo if isinstance(geo, r3.Surface) else None


# ---------------------------------------------------------------- pictures

def picture_object(shape):
    """A picture's rectangle as the one-face brep Rhino's Picture makes,
    its image spread across the face from its bottom left."""
    o, u, v = (np.asarray(shape.plane[k], float) for k in ("origin", "u",
                                                           "v"))
    srf = r3.NurbsSurface.Create(3, False, 2, 2, 2, 2)
    for (i, j), p in {(0, 0): o, (1, 0): o + u, (0, 1): o + v,
                      (1, 1): o + u + v}.items():
        srf.Points[i, j] = r3.Point4d(*p, 1.0)
    for knots in (srf.KnotsU, srf.KnotsV):
        knots[0], knots[1] = 0.0, 1.0
    return r3.Brep.CreateFromSurface(srf)
