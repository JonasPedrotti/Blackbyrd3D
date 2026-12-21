"""The mark a section carries in plan: its letter at both ends of the line
and which way it looks, in the style chosen in Properties. The buttons
there, the sheets and the exports all draw the same parts."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QIcon, QPainter,
                           QPen, QPixmap, QPolygonF)

# what the setting keeps -> its name in Properties
STYLES = {"arrow": "Arrow", "triangle": "Filled triangle",
          "stroke": "Stroke"}
DEFAULT = "arrow"
LETTER_PX = 14
_LINE = 1.4             # one width for the line and what comes out of it
_DASH, _SPACE, _DOT = 16.0, 5.0, 2.5
_GAP = 6.0


def style_of(clip_plane: dict | None) -> str:
    style = (clip_plane or {}).get("mark", DEFAULT)
    return style if style in STYLES else DEFAULT


def letters(name: str) -> tuple[str, str]:
    """What stands at either end: A and A for A-A, and a name that is no
    such pair whole at both."""
    first, dash, last = name.partition("-")
    first, last = first.strip(), last.strip()
    if dash and 0 < len(first) <= 3 and 0 < len(last) <= 3:
        return first, last
    return name, name


def _font() -> QFont:
    font = QFont()
    font.setPixelSize(LETTER_PX)
    font.setBold(True)
    return font


def _sign(at, out, look, style) -> list:
    """The parts of one end without its letter: `out` runs on past the end
    of the line, `look` the way the section looks, both unit."""
    if style == "triangle":
        # one shape with the end of the line: as two, their edges are
        # smoothed apart and leave a step
        h = _LINE / 2
        return [("fill", [at + out * x + look * y for x, y in (
            (-_DASH, -h), (9.0, -h), (0.0, 15.0),
            (-9.0 + 9.0 * _LINE / (15.0 + h), h), (-_DASH, h))])]
    if style == "stroke":
        return [("path", [at - out * _DASH, at, at + look * 16], _LINE)]
    tip = at + look * 24
    return [("path", [at - out * _DASH, at, tip - look * 10], _LINE),
            ("fill", [tip, tip - look * 12 + out * 4.5,
                      tip - look * 12 - out * 4.5])]


# how far each sign reaches past the line's end, and how high the middle
# of its letter stands
_BEYOND = {"arrow": 4.5, "triangle": 9.0, "stroke": 1.0}
_MIDDLE = {"arrow": 11.0, "triangle": 7.0, "stroke": 8.0}


def _end(at, out, look, style, text) -> list:
    """The parts of one end, its letter beside the sign."""
    fm = QFontMetricsF(_font())
    wide = fm.horizontalAdvance(text)
    clear = abs(out[0]) * wide / 2 + abs(out[1]) * fm.capHeight() / 2
    return [*_sign(at, out, look, style),
            ("text", at + out * (_BEYOND[style] + _GAP + clear)
             + look * _MIDDLE[style], text)]


def _past(out, style, text) -> float:
    """How far one end reaches past the end of the line."""
    fm = QFontMetricsF(_font())
    return (abs(out[0]) * fm.horizontalAdvance(text)
            + abs(out[1]) * fm.capHeight() + _BEYOND[style] + _GAP)


def mark_parts(a, b, look, style, name) -> list:
    """The mark on the line from `a` to `b`, in pixels with y down, as
    ("dashed", points, width), ("path", points, width), ("fill", points)
    and ("text", middle, text)."""
    a, b, look = (np.asarray(v, float) for v in (a, b, look))
    length = float(np.linalg.norm(b - a))
    if length < 1.0:
        return []
    if (a[0], -a[1]) > (b[0], -b[1]):
        a, b = b, a                 # the first letter at the left
    along = (b - a) / length
    look = look / (np.linalg.norm(look) or 1.0)
    first, last = letters(name)
    between = [("dashed", [a + along * _DASH, b - along * _DASH], _LINE)] \
        if length > 2 * _DASH + 2 * _SPACE else []
    return [*between, *_end(a, -along, look, style, first),
            *_end(b, along, look, style, last)]


# seen at a slant the signs lie flat in the model, so they are drawn larger
_IN_SPACE = 1.5


def space_parts(a, b, look, style, unit_a, unit_b) -> tuple:
    """The mark lying in the model on the line from `a` to `b`, without
    its letters: (segments (N, 2, 3), triangles (M, 3, 3)). A unit is what
    a pixel covers at that end."""
    a, b, look = (np.asarray(v, float) for v in (a, b, look))
    length = float(np.linalg.norm(b - a))
    along = (b - a) / length
    segments, triangles, inner = [], [], []
    for at, out, unit in ((a, -along, unit_a), (b, along, unit_b)):
        unit = min(unit * _IN_SPACE, length / 100.0)
        for kind, points, *_width in _sign(
                np.zeros(2), np.array([1.0, 0.0]), np.array([0.0, 1.0]),
                style):
            world = [at + (out * p[0] + look * p[1]) * unit for p in points]
            if kind == "fill":
                # every shape is seen whole from its second corner
                world = world[1:] + world[:1]
                triangles += [(world[0], p, q)
                              for p, q in zip(world[1:], world[2:])]
            else:
                segments += zip(world, world[1:])
        inner.append((at - out * _DASH * unit, unit))
    (p, ua), (q, ub) = inner
    unit, rest = (ua + ub) / 2, 2 * _SPACE + _DOT
    left = float(np.linalg.norm(q - p))
    n = min(max(round((left / unit - rest) / (rest + _DASH)), 0), 200)
    fit = left / (n * (rest + _DASH) + rest)
    x = 0.0
    for i in range(n + 1):
        for gap, dash in ((_SPACE, _DOT), (_SPACE, _DASH if i < n else 0.0)):
            x += gap * fit
            if dash:
                segments.append((p + along * x, p + along * (x + dash * fit)))
            x += dash * fit
    return np.asarray(segments, float), np.asarray(triangles, float)


def paint_letter(painter, at, out, text, color):
    """A letter standing off the point `at`, the way `out` runs on the
    screen, both in pixels."""
    fm = QFontMetricsF(_font())
    size = float(np.linalg.norm(out))
    out = np.asarray(out, float) / size if size > 1e-6 \
        else np.array([0.0, -1.0])
    clear = (abs(out[0]) * fm.horizontalAdvance(text)
             + abs(out[1]) * fm.capHeight()) / 2
    _paint(painter, [("text", np.asarray(at, float) + out * (
        clear + _GAP + _BEYOND["triangle"] * _IN_SPACE), text)], color)


def _point(p) -> QPointF:
    return QPointF(float(p[0]), float(p[1]))


def _paint(painter, parts, color):
    painter.setFont(_font())
    for kind, what, *more in parts:
        if kind in ("path", "dashed"):
            pen = QPen(color, more[0])
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            if kind == "dashed":
                # stretched to run from gap to gap between the solid ends
                length = float(np.linalg.norm(what[1] - what[0]))
                rest = 2 * _SPACE + _DOT
                n = max(round((length - rest) / (rest + _DASH)), 0)
                fit = length / (n * (rest + _DASH) + rest) / more[0]
                pen.setDashPattern([d * fit for d in (
                    _DASH, _SPACE, _DOT, _SPACE)])
                pen.setDashOffset(_DASH * fit)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(QPolygonF([_point(p) for p in what]))
        elif kind == "fill":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([_point(p) for p in what]))
        else:
            painter.setPen(color)
            painter.drawText(QRectF(what[0] - 400, what[1] - 40, 800, 80),
                             int(Qt.AlignmentFlag.AlignCenter), more[0])


def paint(painter, a, b, look, style, name, color):
    """The mark on the line from `a` to `b`, all in pixels."""
    _paint(painter, mark_parts(a, b, look, style, name), color)


# --------------------------------------------------------------- on a sheet

UNIT_MM = 0.25          # a pixel of the mark on paper: letters of 3.5 mm


def _within(detail, a, b, name, style):
    """The line cut to the detail's frame, its ends drawn in as far as
    their letters need, or None when nothing is left of it."""
    along = b - a
    length = float(np.linalg.norm(along))
    if length < 1e-9:
        return None
    along = along / length
    lo, hi = -np.inf, np.inf
    for i, (low, size) in enumerate(((detail.x, detail.w),
                                     (detail.y, detail.h))):
        if abs(along[i]) < 1e-9:
            if not low <= a[i] <= low + size:
                return None
            continue
        ends = sorted(((low - a[i]) / along[i],
                       (low + size - a[i]) / along[i]))
        lo, hi = max(lo, ends[0]), min(hi, ends[1])
    room = max(_past(along, style, t) for t in letters(name)) * UNIT_MM + 1.0
    start, end = max(0.0, lo + room), min(length, hi - room)
    if end - start < 2.0:
        return None
    return a + along * start, a + along * end


def sheet_marks(scene, detail) -> list:
    """The marks of the sections a detail shows as a line, each as the
    parts of `mark_parts` in mark pixels off the sheet's origin, y down.
    Where a floor plan was cut is not marked in sections and elevations."""
    from ..core import clipping, geometry
    from ..core.layout import detail_basis
    if detail.perspective:
        return []
    sections = [o for o in clipping.sections_of(scene)
                if o.id != detail.section and not clipping.hidden(scene, o)]
    if not sections:
        return []
    d, right, up = detail_basis(detail)
    axes = np.stack([right, up], axis=1)
    middle = np.array([detail.x + detail.w / 2, detail.y + detail.h / 2])
    left_out = detail.left_out(scene)
    out = []
    for section in sections:
        at = clipping.plane_of(section)
        if (section.id in left_out or at is None
                or clipping.is_level(section)):
            continue
        o, n = (np.asarray(v, float) for v in at)
        if not clipping.seen_in_plan(-d, n):
            continue
        along = np.cross(d, n)
        reach = (np.asarray(geometry.vertex_points(section.shape), float)
                 - o) @ along
        ends = [middle + (o + along * r - np.asarray(detail.target, float))
                @ axes / detail.scale_denom
                for r in (reach.min(), reach.max())]
        style = style_of(section.clip_plane)
        ends = _within(detail, *ends, section.name, style)
        if ends is None:
            continue
        flip = np.array([1.0, -1.0])
        out.append(mark_parts(*(e * flip / UNIT_MM for e in ends),
                              (-n @ axes) * flip, style, section.name))
    return out


def paint_on_sheet(painter, to_dev, k, scene, detail):
    """A detail's section marks in the sheet's ink; `k` is device units to
    the paper mm."""
    marks = sheet_marks(scene, detail)
    if not marks:
        return
    painter.save()
    painter.translate(*to_dev(0.0, 0.0))
    painter.scale(k * UNIT_MM, k * UNIT_MM)
    for parts in marks:
        _paint(painter, parts, QColor(20, 22, 26))
    painter.restore()


def icon(style: str, color: QColor, side: int = 34) -> QIcon:
    """The right-hand end of a section line in this style, in the middle."""
    pix = QPixmap(QSize(side, side) * 2)
    pix.setDevicePixelRatio(2.0)
    pix.fill(Qt.GlobalColor.transparent)
    parts = _sign(np.zeros(2), np.array([1.0, 0.0]), np.array([0.0, -1.0]),
                  style)
    points = np.concatenate([np.asarray(p[1]) for p in parts])
    middle = (points.min(axis=0) + points.max(axis=0)) / 2
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(side / 2 - middle[0], side / 2 - middle[1])
    _paint(p, parts, color)
    p.end()
    return QIcon(pix)
