"""Layout -> PDF export.

Technical/hidden/wireframe details export as true vector linework;
shaded details are rendered to an image via an offscreen framebuffer.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QMarginsF, QPointF, QSizeF, Qt
from PySide6.QtGui import (
    QColor, QFont, QPageLayout, QPageSize, QPainter, QPainterPath,
    QPdfWriter, QPen, QPolygonF,
)

from ..core import linetype as _lt
from ..core.layout import (LABEL_HEIGHT, PLOT_HATCH_MM, PLOT_HIDDEN_MM,
                           detail_label_placed, measured_text, plot_mm)


def export_layout_pdf(window, layout, path: str):
    export_layouts_pdf(window, [layout], path)


def export_layouts_pdf(window, layouts: list, path: str, progress=None):
    """One PDF with a page per layout (sizes may differ per page)."""
    if not layouts:
        raise ValueError("No layouts to export")
    writer = QPdfWriter(path)
    writer.setResolution(600)
    paint_layouts(writer, window, layouts, progress)


RASTER_DPI = 300
RASTER_MAX_PIXELS = 40_000_000


def export_layout_image(window, layout, path: str, tell=None,
                        dpi: float = RASTER_DPI):
    """The composed sheet as a PNG or JPG on white, the same drawing as
    the PDF. A large sheet comes out at less than `dpi` rather than as an
    image too big to hold in memory."""
    from PySide6.QtGui import QImage
    k = dpi / 25.4
    pixels = layout.paper_w * layout.paper_h * k * k
    if pixels > RASTER_MAX_PIXELS:
        k *= (RASTER_MAX_PIXELS / pixels) ** 0.5
    image = QImage(max(1, round(layout.paper_w * k)),
                   max(1, round(layout.paper_h * k)),
                   QImage.Format.Format_RGB32)
    image.setDotsPerMeterX(round(k * 1000))
    image.setDotsPerMeterY(round(k * 1000))
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    try:
        _paint_layout(painter, window, layout, k, tell)
    finally:
        painter.end()
    if not image.save(path, None, 92):
        raise OSError(f"Could not write {path}")
    return image.width(), image.height()


def page_layout(layout) -> QPageLayout:
    """A sheet's page: its paper, landscape or portrait, no margins (the
    sheet draws its own). A standard size is named as one, so a printer is
    asked for A3 turned on its side rather than for a 420 x 297 custom."""
    w, h = layout.paper_w, layout.paper_h
    turn = (QPageLayout.Orientation.Landscape if w > h
            else QPageLayout.Orientation.Portrait)
    size = QPageSize(QSizeF(min(w, h), max(w, h)),
                     QPageSize.Unit.Millimeter, name="",
                     matchPolicy=QPageSize.SizeMatchPolicy.FuzzyMatch)
    return QPageLayout(size, turn, QMarginsF(0, 0, 0, 0),
                       QPageLayout.Unit.Millimeter)


def paint_layouts(device, window, layouts: list, progress=None) -> int:
    """Paint sheets onto a paged device, a page each, each page laid out
    for its own sheet: a PDF writer, or a printer. Returns the pages.
    `progress(fraction, layout)` is told before each sheet and after each
    of its details; answering False stops, and a printer drops the job."""
    if not layouts:
        return 0
    from .progress import Cancelled
    n = len(layouts)
    device.setPageLayout(page_layout(layouts[0]))
    painter = QPainter(device)
    try:
        for i, lay in enumerate(layouts):

            def tell(part, i=i, lay=lay):
                if progress is not None and                         progress((i + part) / n, lay) is False:
                    raise Cancelled(lay.name)

            tell(0.0)
            if i > 0:
                device.setPageLayout(page_layout(lay))
                device.newPage()
            _paint_layout(painter, window, lay, device.resolution() / 25.4,
                          tell)
    except Cancelled:
        if hasattr(device, "abort"):
            device.abort()
        raise
    finally:
        painter.end()
    return len(layouts)


def _paint_layout(painter: QPainter, window, layout, k: float, tell=None):
    """k = device dots per millimetre. Paper y-up -> device y-down.
    `tell(part)` hears how far through the sheet's details it is."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    def pt(x, y):
        return (x * k, (layout.paper_h - y) * k)

    lv = window.viewport.layout_view

    details = list(layout.details)
    for done, detail in enumerate(details, 1):
        if detail.display_mode in ("shaded", "ghosted", "plaster", "plastercolor"):
            _paint_detail_raster(painter, window, detail, layout, k)
        else:
            _paint_detail_vector(painter, lv, detail, layout, k)
        if detail.show_border:
            painter.setPen(QPen(QColor(60, 65, 75), 0.25 * k))
            x0, y0 = pt(detail.x, detail.y + detail.h)
            painter.drawRect(int(x0), int(y0),
                             int(detail.w * k), int(detail.h * k))
        placed = detail_label_placed(detail, window.scene.units)
        if placed:
            painter.setPen(QPen(QColor(90, 95, 105)))
            font = QFont("sans")
            font.setPixelSize(int(LABEL_HEIGHT * k))
            painter.setFont(font)
            metrics = painter.fontMetrics()
            for text, x, y, align in placed:
                lx, ly = pt(x, y)
                if align == "right":
                    lx -= metrics.horizontalAdvance(text)
                painter.drawText(int(lx), int(ly), text)
        if tell is not None:
            tell(done / (len(details) + 1))

    _paint_paper_objects(painter, layout, k, pt)

    from ..ui import annot_paint
    scene = window.scene
    idx = 1
    for i, l in enumerate(scene.layouts):
        if l.id == layout.id:
            idx = i + 1
    annot_paint.draw_all(painter, pt, k, layout, scene, sheet_index=idx,
                         sheet_count=max(len(scene.layouts), 1))


def _fit_dashes(pen, pattern, width_mm, poly_mm):
    """Lay a paper-mm `pattern` on `pen` for one polyline, as the screen
    lays it (linetype.fitted). Qt counts dashes and their offset in pen
    widths."""
    if len(poly_mm) < 2:
        return
    length = float(np.linalg.norm(np.diff(poly_mm, axis=0), axis=1).sum())
    closed = (len(poly_mm) > 2
              and float(np.linalg.norm(poly_mm[-1] - poly_mm[0])) < 1e-9)
    pat, phase = _lt.fitted(pattern, length, closed)
    w = max(width_mm, 0.01)
    pen.setDashPattern([max(v, 0.01) / w for v in pat])
    pen.setDashOffset(phase / w)


def _paint_paper_objects(painter, layout, k, pt):
    """Geometry drawn on the paper itself, in millimetres.

    Over the details, the way it is on screen: a border or a bubble drawn on top
    of a view is meant to be seen. Its lineweight is millimetres on the printed
    sheet, which is exactly what this is printing, so it needs no adjusting.
    """
    for obj in layout.objects:
        width = max(obj.lineweight, 0.01) * k
        pen = QPen(QColor(*[int(c * 255) for c in obj.color])
                   if obj.color else QColor(15, 15, 18), width)
        # Qt dash units are multiples of the pen width, so a paper-mm pattern
        # has to be divided by the weight it is drawn at
        pattern = _lt.pattern_for(obj.linetype)
        for poly in obj.polylines:
            if pattern:
                _fit_dashes(pen, pattern, obj.lineweight,
                            np.asarray(poly, float)[:, :2])
            painter.setPen(pen)
            painter.drawPolyline(QPolygonF(
                [QPointF(*pt(p[0], p[1])) for p in poly]))


def _paint_detail_vector(painter, layout_view, detail, layout, k):
    data = layout_view._detail_hlr(detail)
    cx = detail.x + detail.w / 2
    cy = detail.y + detail.h / 2
    s = 1.0 / detail.scale_denom

    painter.save()
    painter.setClipRect(int(detail.x * k),
                        int((layout.paper_h - detail.y - detail.h) * k),
                        int(detail.w * k), int(detail.h * k))

    def draw_polys(polys, pen, pattern=None, width_mm=0.0):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QPolygonF
        for poly in polys:
            if pattern:
                _fit_dashes(pen, pattern, width_mm,
                            np.asarray(poly, float)[:, :2] * s)
            painter.setPen(pen)
            qpoly = QPolygonF()
            for p in poly:
                x = (cx + p[0] * s) * k
                y = (layout.paper_h - (cy + p[1] * s)) * k
                qpoly.append(QPointF(x, y))
            painter.drawPolyline(qpoly)

    def paint_fills(key):
        hatches = data.get(key) or []
        looks = getattr(layout_view, "hatch_looks", None)
        if not hatches or looks is None:
            return
        from PySide6.QtCore import QPointF

        from ..core.layout import detail_hatches
        from ..ui.annot_paint import HATCH_INK, SOLID_FILL
        floods, lines = detail_hatches(hatches,
                                       looks(data, key, printing=True),
                                       cx, cy, s)
        painter.setPen(Qt.PenStyle.NoPen)
        for color, tris in floods:
            painter.setBrush(SOLID_FILL if color is None
                             else QColor.fromRgbF(*color[:3]))
            painter.drawPath(_triangles_path(tris, k, layout.paper_h))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for color, width, segs in lines:
            painter.setPen(QPen(HATCH_INK if color is None
                                else QColor.fromRgbF(*color[:3]),
                                plot_mm(width, PLOT_HATCH_MM) * k))
            for a, b in segs:
                painter.drawLine(
                    QPointF(a[0] * k, (layout.paper_h - a[1]) * k),
                    QPointF(b[0] * k, (layout.paper_h - b[1]) * k))

    _paint_detail_pictures(painter, layout_view, detail, layout, k)
    # Hatches under everything else, each on its background and in its
    # colour, as the sheet shows them (#91).
    paint_fills("hatches")

    if detail.display_mode == "hidden":
        pen_h = QPen(QColor(110, 110, 120), PLOT_HIDDEN_MM * k)
        pen_h.setDashPattern([4.0, 2.5])
        draw_polys(data["hidden"], pen_h)
    # Visible edges plot at their layer's print width; a layer left at the
    # device default plots the thin default line the detail has always used.
    # Each in its layer's print colour, near-black unless a layer says
    # otherwise: a plot is black-on-white whatever the screen shows.
    # Qt dash units are multiples of pen width, so a paper-mm dash pattern is
    # divided by the width the pen is actually drawn at.
    from ..core import linetype as _lt
    for width_mm, name, color, polys in _print_groups(layout_view, data):
        mm = plot_mm(width_mm)
        pen = QPen(QColor.fromRgbF(*color), mm * k)
        draw_polys(polys, pen, _lt.pattern_for(name), mm)
    regions = data.get("cut") or []
    if regions:
        # The same answer the screen draws, so a bore that is open on
        # screen is open on paper.
        from ..core.layout import SectionFill, cut_patterns, section_drawing
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QPolygonF
        region_fills = getattr(layout_view, "_region_fills", None)
        fills = (region_fills(data) if region_fills is not None
                 else [SectionFill(p or "lines") for p in cut_patterns(data)])
        lines, outlines, floods = section_drawing(regions, cx, cy, s, fills)
        # Under the hatching and the outline: what is poched on a section
        # is drawn behind its own edges, a colour is opaque, and a face's
        # background (#91) is the ground its hatch lies on.
        from ..ui import annot_paint
        for color, rings in floods:
            annot_paint.fill_cut_solid(
                painter, lambda x, y: (x * k, (layout.paper_h - y) * k),
                [rings], color)
        for color, segs in lines:
            painter.setPen(QPen(QColor(60, 62, 70) if color is None
                                else QColor.fromRgbF(*color[:3]), 0.15 * k))
            for a, b in segs:
                painter.drawLine(
                    QPointF(a[0] * k, (layout.paper_h - a[1]) * k),
                    QPointF(b[0] * k, (layout.paper_h - b[1]) * k))
        # Each face's cut line at its own width on the paper, in ink unless
        # its section says a colour (#82).
        for color, width_mm, rings in outlines:
            painter.setPen(QPen(QColor(10, 10, 12) if color is None
                                else QColor.fromRgbF(*color[:3]),
                                width_mm * k))
            for loop in rings:
                ring = list(loop) + [loop[0]]  # closed, or a side is missing
                painter.drawPolyline(QPolygonF(
                    [QPointF(x * k, (layout.paper_h - y) * k)
                     for x, y in ring]))
    # Text over all of it, its background hiding what lies behind it.
    paint_fills("texts")
    painter.restore()


# What a detail's lines plot in when nothing says: near black.
_PLOT_INK = (15 / 255, 15 / 255, 18 / 255)


def _print_groups(layout_view, data) -> list:
    """A detail's visible lines as (width mm, linetype, colour, polylines),
    one pen each: each object at its layer's print width and in its
    layer's print colour, those that plot alike put together."""
    by_obj = data.get("visible_by_obj")
    scene = getattr(getattr(layout_view, "vp", None), "scene", None)
    if not by_obj or scene is None:
        groups = data.get("visible_groups")
        if groups is None:
            groups = [(0.0, "Continuous", data["visible"])] + \
                     [(0.0, n, p) for n, p in data.get("visible_lt", [])]
        return [(w, n, _PLOT_INK, p) for w, n, p in groups]
    pens: dict = {}
    for oid, name, polys in by_obj:
        obj = scene.get(oid) if oid is not None else None
        width = scene.print_width_of(obj) if obj is not None else 0.0
        color = (tuple(scene.print_color_of(obj)) if obj is not None
                 else _PLOT_INK)
        if color == (0.0, 0.0, 0.0):
            color = _PLOT_INK
        key = (round(float(width), 6), name or "Continuous", color)
        pens.setdefault(key, []).extend(polys)
    return [(w, n, c, polys) for (w, n, c), polys in pens.items()]


def _triangles_path(tris, k: float, paper_h: float) -> QPainterPath:
    """Triangles in paper mm as one path to fill on the page.

    A hatch's background is its face and a dot is a small circle, both
    handed over as triangles, and filled one by one every two of them
    leave a hairline where a viewer's antialiasing of their two edges
    meets. Filled as one path the edges they share are inside it. Each is
    turned the same way first, so the winding rule fills where they touch
    rather than cancelling there."""
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    dev = np.asarray(tris, float).reshape(-1, 3, 2) * k
    if not len(dev):
        return path
    dev[..., 1] = paper_h * k - dev[..., 1]
    a, b, c = dev[:, 0], dev[:, 1], dev[:, 2]
    turned = ((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1])
              - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])) < 0
    dev[turned] = dev[turned][:, ::-1]
    for tri in dev.tolist():
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in tri]))
        path.closeSubpath()
    return path


def picture_transform(plane, width: int, height: int, to_dev):
    """The QTransform that lays an image of width x height pixels on its
    plane as `to_dev` (model point -> device x, y) sees it. Orthographic,
    so the plane's three corners settle it."""
    from PySide6.QtGui import QTransform
    o, u, v = (np.asarray(plane[key], float) for key in ("origin", "u", "v"))
    a = np.asarray(to_dev(o), float)
    du = np.asarray(to_dev(o + u), float) - a
    dv = np.asarray(to_dev(o + v), float) - a
    # row 0 of the image is the plane's far side, along v
    return QTransform(du[0] / width, du[1] / width,
                      -dv[0] / height, -dv[1] / height,
                      a[0] + dv[0], a[1] + dv[1])


def _paint_detail_pictures(painter, layout_view, detail, layout, k):
    """The model's pictures in a vector detail, an orthophoto above all,
    rastered at about 300 dpi to the detail's own frame so the page holds
    only what shows, not the whole image."""
    vp = getattr(layout_view, "vp", None)
    if vp is None or detail.perspective:
        return
    pictures = vp.detail_pictures(detail)
    if not pictures:
        return
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage

    from ..ui.layout_view import detail_direction
    from ..ui.viewport import _read_texture_image
    q = 12.0
    px_w = max(int(detail.w * q), 1)
    px_h = max(int(detail.h * q), 1)
    _d, right, up = detail_direction(detail)
    target = np.asarray(detail.target, float)
    s = 1.0 / detail.scale_denom

    def to_buf(p):
        rel = np.asarray(p, float) - target
        return ((detail.w / 2 + float(rel @ right) * s) * q,
                (detail.h / 2 - float(rel @ up) * s) * q)

    buf = QImage(px_w, px_h, QImage.Format.Format_ARGB32_Premultiplied)
    buf.fill(Qt.GlobalColor.transparent)
    bp = QPainter(buf)
    bp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    bp.setRenderHint(QPainter.RenderHint.Antialiasing)
    drawn = False
    for pic in pictures:
        plane = pic.plane
        img = _read_texture_image(plane.get("path", ""),
                                  plane.get("image_data"))
        if img.isNull():
            continue
        tris = np.asarray(pic.vertices, float)[np.asarray(pic.triangles)]
        flat = np.asarray([to_buf(p) for p in tris.reshape(-1, 3)])
        flat[:, 1] = px_h - flat[:, 1]      # _triangles_path flips it back
        bp.save()
        bp.setClipPath(_triangles_path(flat.reshape(-1, 3, 2), 1.0, px_h))
        bp.setOpacity(float(plane.get("alpha", 1.0)))
        bp.setTransform(picture_transform(plane, img.width(), img.height(),
                                          to_buf))
        bp.drawImage(0, 0, img)
        bp.restore()
        drawn = True
    bp.end()
    if drawn:
        painter.drawImage(QRectF(detail.x * k,
                                 (layout.paper_h - detail.y - detail.h) * k,
                                 detail.w * k, detail.h * k), buf)


def _paint_detail_raster(painter, window, detail, layout, k):
    px_w = max(int(detail.w * 12), 64)      # ~300 dpi
    px_h = max(int(detail.h * 12), 64)
    img = window.viewport.render_detail_image(detail, px_w, px_h)
    if img is None:
        return
    from PySide6.QtCore import QRectF
    target = QRectF(detail.x * k,
                    (layout.paper_h - detail.y - detail.h) * k,
                    detail.w * k, detail.h * k)
    painter.drawImage(target, img)


def _paint_dim(painter, dim, layout, k, pt, scene=None):
    a = np.array([dim.x1, dim.y1])
    b = np.array([dim.x2, dim.y2])
    d = b - a
    length = np.linalg.norm(d)
    if length < 1e-9:
        return
    d = d / length
    n = np.array([-d[1], d[0]])
    ao, bo = a + n * dim.offset, b + n * dim.offset
    pen = QPen(QColor(45, 70, 130), 0.18 * k)
    painter.setPen(pen)
    from PySide6.QtCore import QPointF

    def line(p, q):
        painter.drawLine(QPointF(*pt(p[0], p[1])), QPointF(*pt(q[0], q[1])))

    line(a, ao + n * 2)
    line(b, bo + n * 2)
    line(ao, bo)
    for tip, direction in ((ao, d), (bo, -d)):
        w = direction * 2.2
        perp = n * 0.7
        line(tip, tip + w + perp)
        line(tip, tip + w - perp)
    mid = (a + b) / 2 + n * (dim.offset + 2.0)
    text = dim.text or measured_text(dim, length, scene)
    font = QFont("sans")
    font.setPixelSize(int(3.2 * k))
    painter.setFont(font)
    tx, ty = pt(mid[0], mid[1])
    painter.drawText(int(tx) - int(6 * k / 3.2), int(ty), text)
