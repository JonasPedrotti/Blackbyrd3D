"""Text as curves, via Qt font outlines."""

from __future__ import annotations

import functools
import sys
import threading

from .text_object import TextShape


def headless_platform() -> str:
    """The Qt platform for a process without windows. Qt's offscreen
    platform finds no fonts on Windows and sets every letter as a blank
    box, so there the native one is used, which needs no window either."""
    return "windows" if sys.platform == "win32" else "offscreen"


def ensure_font_app():
    """A Qt application to read fonts with, started headless when the
    process has none, as an import helper or a script does."""
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance()
    if app is None:
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", headless_platform())
        app = ensure_font_app._app = QGuiApplication([])
    return app


@functools.cache
def _metrics(font_family: str):
    """`font_family`'s metrics at 2048 pixels, enough that rounding them is
    far below anything drawn."""
    from PySide6.QtGui import QFont, QFontMetricsF

    ensure_font_app()
    font = QFont(font_family)
    font.setPixelSize(2048)
    return QFontMetricsF(font)


def cap_height_ratio(font_family: str = "sans") -> float:
    """A font's capital height for each unit of its size, its em: 0.714 for
    Noto Sans. The size has room for ascenders, descenders and accents too,
    so text whose capitals are `h` tall is set in a font `h / ratio` big."""
    return _metrics(font_family).capHeight() / 2048


def text_advance(text: str, font_family: str = "sans") -> float:
    """How far a line of `text` runs in a font, for each unit of its size."""
    return _metrics(font_family).horizontalAdvance(text) / 2048


def _font(font_family: str, bold: bool, font_style: str):
    from PySide6.QtGui import QFont, QFontDatabase

    ensure_font_app()
    if font_style:
        font = QFontDatabase.font(font_family, font_style, 12)
    else:
        font = QFont(font_family)
        font.setBold(bold)
    # Use enough resolution to keep font metric rounding below model precision.
    font.setPixelSize(2048)
    return font


# How a text's lines stand on its origin: the top of the first line's
# capitals, halfway between that and the last baseline, or the last
# baseline. None is how text was set before there was a choice, the first
# baseline on the origin, kept so that nothing saved then moves.
VERTICALS = ("top", "middle", "bottom")


def _first_baseline(vertical, rows: int, metrics) -> float:
    """How far below the origin the first baseline sits, in the font's
    pixels."""
    cap = metrics.capHeight()
    drop = (rows - 1) * metrics.lineSpacing()
    return {None: 0.0, "top": cap, "middle": (cap - drop) / 2,
            "bottom": -drop}[vertical]


def text_path(text: str, height: float, font_family: str = "sans",
              bold: bool = False, *, font_style: str = "",
              alignment: str = "left", vertical: str | None = None):
    """Font outlines in model units, stood on the origin as `vertical`
    says (VERTICALS), the first baseline on it for None.

    The returned Qt path uses downward-positive Y. Each line aligns its font
    advance to the origin, and ``height`` is the font's capital-letter height.
    Rendering and modelling can share these exact outlines and metrics.
    """
    import math
    from PySide6.QtGui import QFontMetricsF, QPainterPath, QTransform
    from . import geometry

    if not text.strip():
        raise geometry.GeometryError("Empty text")
    if not math.isfinite(height) or height <= 0:
        raise geometry.GeometryError("Text height must be positive and finite")
    if alignment not in ("left", "center", "right"):
        raise geometry.GeometryError("Text alignment must be left, center or right")
    if vertical is not None and vertical not in VERTICALS:
        raise geometry.GeometryError("Text must stand at its top, middle or bottom")
    font = _font(font_family, bold, font_style)
    metrics = QFontMetricsF(font)
    cap_height = metrics.capHeight()
    if cap_height <= 0:
        raise geometry.GeometryError("Font has no capital-letter height")

    path = QPainterPath()
    factor = {"left": 0.0, "center": 0.5, "right": 1.0}[alignment]
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first = _first_baseline(vertical, len(lines), metrics)
    for row, line in enumerate(lines):
        path.addText(-factor * metrics.horizontalAdvance(line),
                     first + row * metrics.lineSpacing(), font, line)
    if path.isEmpty():
        raise geometry.GeometryError("Font produced no outlines")
    scale = float(height) / cap_height
    return QTransform().scale(scale, scale).map(path)


def text_curves(text: str, height: float, font_family: str = "sans",
                bold: bool = False, *, font_style: str = "",
                alignment: str = "left", vertical: str | None = None) -> list:
    """Closed line/Bezier glyph contours on XY, preserving separate counters.

    The lines stand on the origin as `vertical` says (see text_path),
    positive Y points up, and subsequent lines extend down. ``height``
    specifies the font's capital-letter height.
    """
    from . import geometry

    path = text_path(text, height, font_family, bold,
                     font_style=font_style, alignment=alignment,
                     vertical=vertical)
    curves = _wires(_elements(path))
    if not curves:
        raise geometry.GeometryError("No text outlines produced")
    return curves


def _elements(path) -> list:
    """A Qt path's elements as plain (kind, x, y) tuples, kind being 0
    move, 1 line, 2 the first point of a cubic and 3 the rest of it."""
    out = []
    for index in range(path.elementCount()):
        element = path.elementAt(index)
        out.append((element.type.value, element.x, element.y))
    return out


def _wires(elements) -> list:
    """Closed wires on XY from path elements whose Y points down."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.Geom import Geom_BezierCurve
    from OCP.Precision import Precision
    from OCP.TColgp import TColgp_Array1OfPnt
    from OCP.gp import gp_Pnt
    from . import geometry

    tolerance = Precision.Confusion_s()

    curves = []
    wire = None
    start = current = None

    def point(index):
        _kind, x, y = elements[index]
        return gp_Pnt(x, -y, 0.0)

    def finish_contour():
        if wire is None or not wire.IsDone():
            return
        if not current.IsEqual(start, tolerance):
            wire.Add(BRepBuilderAPI_MakeEdge(current, start).Edge())
        if not wire.IsDone():
            raise geometry.GeometryError("Unable to close a text outline")
        curves.append(wire.Wire())

    index = 0
    while index < len(elements):
        kind = elements[index][0]
        if kind == 0:
            finish_contour()
            wire = BRepBuilderAPI_MakeWire()
            start = current = point(index)
        elif kind == 1:
            end = point(index)
            if not current.IsEqual(end, tolerance):
                wire.Add(BRepBuilderAPI_MakeEdge(current, end).Edge())
            current = end
        elif kind == 2:
            poles = TColgp_Array1OfPnt(1, 4)
            poles.SetValue(1, current)
            for offset in range(3):
                poles.SetValue(offset + 2, point(index + offset))
            wire.Add(BRepBuilderAPI_MakeEdge(Geom_BezierCurve(poles)).Edge())
            current = point(index + 2)
            index += 2
        index += 1
    finish_contour()
    return curves


# Text is drawn the way a desktop draws it: each glyph of a font is filled
# and meshed once, and a line of text is copies of those set where the
# layout puts them. Keyed by the font a glyph came from and its index.
_glyph_lock = threading.Lock()
_glyph_outlines: dict = {}
_glyph_meshes: dict = {}
# How closely a glyph's mesh follows its curves, in the 2048 pixel em.
GLYPH_DEFLECTION = 4.0


def glyph_layout(text: str, font_family: str = "sans", bold: bool = False, *,
                 font_style: str = "", alignment: str = "left",
                 vertical: str | None = None):
    """(cap height, placements) for `text` as `text_path` sets it, before
    scaling: each placement is (glyph key, x, y), the glyph's origin in
    the font's pixels with Y down. None when the glyphs would not add up
    to the same outlines, as they do not for a synthesised bold."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QFontMetricsF, QPainterPath, QTextLayout

    font = _font(font_family, bold, font_style)
    metrics = QFontMetricsF(font)
    factor = {"left": 0.0, "center": 0.5, "right": 1.0}.get(alignment)
    if factor is None or metrics.capHeight() <= 0 \
            or (vertical is not None and vertical not in VERTICALS):
        return None
    reference = QPainterPath()
    placements = []
    ink = QRectF()
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first = _first_baseline(vertical, len(lines), metrics)
    for row, line in enumerate(lines):
        x0 = -factor * metrics.horizontalAdvance(line)
        y0 = first + row * metrics.lineSpacing()
        reference.addText(x0, y0, font, line)
        layout = QTextLayout(line, font)
        layout.beginLayout()
        laid = layout.createLine()
        layout.endLayout()
        if not laid.isValid():
            continue
        for run in laid.glyphRuns():
            raw = run.rawFont()
            face = (raw.familyName(), raw.styleName(), raw.weight(),
                    raw.style().value, raw.pixelSize())
            for index, at in zip(run.glyphIndexes(), run.positions()):
                key = (face, index)
                held = _glyph_outlines.get(key)
                if held is None:
                    path = raw.pathForGlyph(index)
                    held = (_elements(path), path.boundingRect())
                    _glyph_outlines[key] = held
                x, y = x0 + at.x(), y0 + at.y() - laid.ascent()
                if not held[1].isEmpty():
                    ink = ink.united(held[1].translated(x, y))
                placements.append((key, x, y))
    want = reference.boundingRect()
    if not all(abs(a - b) < 0.5 for a, b in zip(
            (ink.left(), ink.top(), ink.right(), ink.bottom()),
            (want.left(), want.top(), want.right(), want.bottom()))):
        return None
    return metrics.capHeight(), placements


def glyph_mesh(key):
    """A glyph's filled mesh in the font's pixels, Y up: (corners (N, 2),
    which way each corner's face looks along Z (N,), triangles (M, 3),
    the region each triangle fills (M,), (low, high) corners of its
    outline's box or None for a blank). None if its outline does not
    close into regions."""
    held = _glyph_meshes.get(key, _glyph_lock)
    if held is not _glyph_lock:
        return held
    built = _mesh_glyph(_glyph_outlines[key][0])
    with _glyph_lock:
        _glyph_meshes[key] = built
    return built


def _mesh_glyph(outline):
    import numpy as np
    from . import geometry
    from .tessellate import tessellate

    wires = _wires(outline)
    if not wires:
        return (np.zeros((0, 2)), np.zeros(0), np.zeros((0, 3), np.uint32),
                np.zeros(0, np.int32), None)
    try:
        faces = geometry.planar_regions(wires)
    except Exception:                                  # noqa: BLE001
        return None
    if not faces:
        return None
    mesh = tessellate(geometry.make_compound(faces), GLYPH_DEFLECTION)
    if not len(mesh.triangles):
        return None
    lo, hi = geometry.bbox(geometry.make_compound(wires))
    return (np.asarray(mesh.vertices, float)[:, :2],
            np.sign(np.asarray(mesh.normals, float)[:, 2]),
            np.asarray(mesh.triangles, np.uint32),
            np.asarray(mesh.face_of_triangle, np.int32),
            (np.asarray(lo[:2], float), np.asarray(hi[:2], float)))
