"""Layout annotation rendering, shared by the viewport overlay and the PDF
exporter. All functions take a `to_dev(x_mm, y_mm) -> (X, Y)` mapper and
`k` = device units per paper millimetre."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QPainter, QPen,
                           QPolygonF, QTransform)

from ..core.layout import (MAX_PAPER_SEGMENTS, annotation_style, font_size,
                           letters_capitals, measured_text, note_text_height,
                           resolve_associative)

INK = QColor(25, 25, 30)
DIM_INK = QColor(45, 70, 130)
HATCH_INK = QColor(70, 72, 80)
# Solid is the ink of a hatch's lines, as solid as they are: a fill drawn
# see-through read as a tint rather than a hatch. A cut's own edges are
# drawn after it, so a poched wall still sits behind them.
SOLID_FILL = QColor(HATCH_INK)
# A locked annotation on screen, as a locked object in the model goes grey.
LOCKED_OPACITY = 0.4


def style_of(scene, name: str) -> dict:
    """Named annotation style merged over the Standard defaults."""
    return annotation_style(scene, name)


def _font(k: float, height_mm: float) -> QFont:
    """A font `height_mm` big. That is its size, its em: its capitals are
    about 0.71 of it. The sheet's own text, the title block and the like,
    is sized this way; lettering given a height uses `_lettering`."""
    f = QFont("sans")
    f.setPixelSize(max(int(height_mm * k), 4))
    return f


def _lettering(k: float, height_mm: float, scene) -> QFont:
    """The font for sheet text `height_mm` high, as `scene` measures it
    (layout.letters_capitals)."""
    return _font(k, font_size(height_mm, scene))


def _line(painter, to_dev, a, b):
    painter.drawLine(QPointF(*to_dev(a[0], a[1])),
                     QPointF(*to_dev(b[0], b[1])))


LABEL_INK = QColor(90, 95, 105)


def draw_detail_label(painter, to_dev, k, detail, units, extra="",
                      min_px=1):
    """A detail's label, its title over its scale, on white when it asks
    for it. `k` is device units to the paper mm, `min_px` the smallest
    lettering worth drawing."""
    from PySide6.QtCore import QPointF, QRectF
    from ..core.layout import detail_label_placed, label_height_of
    placed = detail_label_placed(detail, units, extra)
    if not placed:
        return
    font = QFont("sans")
    font.setPixelSize(max(int(round(label_height_of(detail) * k)), min_px))
    painter.setFont(font)
    metrics = painter.fontMetrics()
    rows = []
    for text, x, y, align in placed:
        dx, dy = to_dev(x, y)
        width = metrics.horizontalAdvance(text)
        rows.append((text, dx - width if align == "right" else dx, dy,
                     width))
    if detail.label_background:
        pad = 0.15 * metrics.height()
        left = min(r[1] for r in rows) - pad
        right = max(r[1] + r[3] for r in rows) + pad
        top = min(r[2] for r in rows) - metrics.ascent() - pad
        bottom = max(r[2] for r in rows) + metrics.descent() + pad
        painter.fillRect(QRectF(left, top, right - left, bottom - top),
                         QColor(255, 255, 255))
    painter.setPen(QPen(LABEL_INK))
    for text, dx, dy, _width in rows:
        painter.drawText(QPointF(dx, dy), text)


def draw_note(painter, to_dev, k, note, scene=None):
    height = note_text_height(note, scene)
    if note.background:
        from PySide6.QtCore import QPointF, QRectF
        from ..core.layout import annotation_bounds
        x0, y0, x1, y1 = annotation_bounds("note", note, scene)
        painter.fillRect(QRectF(QPointF(*to_dev(x0, y1)),
                                QPointF(*to_dev(x1, y0))).normalized(),
                         QColor(255, 255, 255))
    if note.font_family:
        from ..core.text import text_path
        path = text_path(note.text, height, note.font_family,
                         font_style=note.font_style, alignment=note.alignment,
                         vertical=note.vertical)
        x, y = to_dev(note.x, note.y)
        # The glyph path and device coordinates both point down from the
        # baseline; the paper mapper supplies the baseline's device position.
        painter.fillPath(QTransform().translate(x, y).scale(k, k).map(path), INK)
        return
    painter.setPen(QPen(INK))
    painter.setFont(_lettering(k, height, scene))
    for i, line in enumerate((note.text or "").split("\n")):
        x, y = to_dev(note.x, note.y - i * height * 1.6)
        painter.drawText(int(x), int(y), line)


def _arrow_segments(tip, direction, size=2.2) -> list:
    d = np.asarray(direction, float)
    n = np.linalg.norm(d)
    if n < 1e-12:
        return []
    d = d / n
    perp = np.array([-d[1], d[0]])
    tip = np.asarray(tip, float)
    return [(tip, tip + d * size + perp * size * 0.32),
            (tip, tip + d * size - perp * size * 0.32)]


def leader_parts(leader):
    """A leader as (segments, texts) in paper mm, or None. Texts are
    (x, baseline y, lettering height mm, text), the print and the DXF
    alike; the dimension parts below are given the same way."""
    pts = leader.points
    if len(pts) < 2:
        return None
    segs = list(zip(pts[:-1], pts[1:]))
    segs += _arrow_segments(pts[0], (pts[1][0] - pts[0][0],
                                     pts[1][1] - pts[0][1]))
    return segs, [(pts[-1][0] + 1.5, pts[-1][1], leader.height,
                   leader.text)]


def lin_dim_parts(dim, scene=None):
    """A linear dimension as (segments, text); its text sits centred on
    its x."""
    a = np.array([dim.x1, dim.y1])
    b = np.array([dim.x2, dim.y2])
    d = b - a
    length = np.linalg.norm(d)
    if length < 1e-9:
        return None
    d = d / length
    n = np.array([-d[1], d[0]])
    st = style_of(scene, getattr(dim, "style", ""))
    ao, bo = a + n * dim.offset, b + n * dim.offset
    segs = [(a, ao + n * 2), (b, bo + n * 2), (ao, bo)]
    segs += _arrow_segments(ao, d, st["arrow_size"])
    segs += _arrow_segments(bo, -d, st["arrow_size"])
    text = dim.text or measured_text(dim, length, scene)
    mid = (a + b) / 2 + n * (dim.offset + 2.2)
    return segs, (mid[0], mid[1], st["text_height"], text)


def radial_dim_parts(dim, scene=None):
    c = np.array([dim.cx, dim.cy])
    p = np.array([dim.px, dim.py])
    d = p - c
    r = np.linalg.norm(d)
    if r < 1e-9:
        return None
    d = d / r
    start = c - d * r if dim.diameter else c
    segs = [(start, p + d * 4)] + _arrow_segments(p, -d)
    if dim.diameter:
        segs += _arrow_segments(start, d)
    prefix = "Ø" if dim.diameter else "R"
    text = dim.text or prefix + measured_text(
        dim, r * (2 if dim.diameter else 1), scene)
    label = p + d * 5
    return segs, [(label[0], label[1], 3.2, text)]


def angular_dim_parts(dim):
    v = np.array([dim.vx, dim.vy])
    a1 = math.atan2(dim.y1 - dim.vy, dim.x1 - dim.vx)
    a2 = math.atan2(dim.y2 - dim.vy, dim.x2 - dim.vx)
    sweep = (a2 - a1) % (2 * math.pi)
    if sweep > math.pi:
        a1, a2 = a2, a1
        sweep = 2 * math.pi - sweep
    r = dim.radius
    segs = [(v, v + np.array([math.cos(a), math.sin(a)]) * (r + 3))
            for a in (a1, a2)]
    steps = max(int(math.degrees(sweep) / 5), 2)
    arc = [v + np.array([math.cos(a1 + sweep * i / steps),
                         math.sin(a1 + sweep * i / steps)]) * r
           for i in range(steps + 1)]
    segs += list(zip(arc[:-1], arc[1:]))
    mid_ang = a1 + sweep / 2
    label = v + np.array([math.cos(mid_ang), math.sin(mid_ang)]) * (r + 3)
    return segs, [(label[0], label[1], 3.2, f"{math.degrees(sweep):.1f}°")]


def _draw_parts(painter, to_dev, k, parts, scene, pen):
    segs, texts = parts
    painter.setPen(pen)
    for a, b in segs:
        _line(painter, to_dev, a, b)
    for x, y, height, text in texts:
        painter.setFont(_lettering(k, height, scene))
        tx, ty = to_dev(x, y)
        painter.drawText(int(tx), int(ty), text)


def draw_leader(painter, to_dev, k, leader, scene=None):
    parts = leader_parts(leader)
    if parts is not None:
        _draw_parts(painter, to_dev, k, parts, scene,
                    QPen(INK, max(0.18 * k, 1.0)))


def fill_cut_solid(painter, to_dev, regions, color=None):
    """Flood the cut faces of a section that name a solid material, in
    `color` (r, g, b in 0..1) or, with none, the grey poché of ink.

    `regions` are the solid rings `cut_hatching` hands back, in paper
    millimetres: for each face the ring round the outside first and
    whatever is punched out of it after. The rest of a cut is line
    segments and goes out with the linework; this is the part only a
    painter can draw, so the screen and the plot both come here.

    One path per face, not one for the lot: cut faces overlap on the
    page all the time, and even-odd across two of them would leave the
    overlap unpainted. Nothing is outlined here: the cut draws its own
    lines, after the floods, each face's in its own pen.
    """
    from PySide6.QtGui import QPainterPath
    if not regions:
        return
    fill = SOLID_FILL if color is None else QColor.fromRgbF(*color[:3])
    for rings in regions:
        path = QPainterPath()
        path.setFillRule(Qt.OddEvenFill)      # the bore stays unpainted
        for ring in rings:
            path.addPolygon(QPolygonF([QPointF(*to_dev(x, y))
                                       for x, y in ring]))
            path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawPath(path)
    painter.setBrush(QColor(0, 0, 0, 0))


def draw_hatch(painter, to_dev, k, hatch, scene=None):
    """A sheet's hatch, its pattern looked up in the drawing's library
    when it is not one of the app's own (#92). Its fill only: the edge of
    a hatch is the linework drawn round it, as in Rhino and AutoCAD."""
    from ..core.hatch_patterns import dot_polygon, fill_segments, resolve
    pts = hatch.points
    if len(pts) < 3:
        return
    # A hole is filled like no material at all, which is the whole of the
    # difference between a pipe and a bar.
    rings = [pts] + [r for r in (getattr(hatch, "holes", None) or [])
                     if len(r) >= 3]
    polys = [QPolygonF([QPointF(*to_dev(p[0], p[1])) for p in ring])
             for ring in rings]
    color = getattr(hatch, "color", None)
    ink = HATCH_INK if color is None else QColor.fromRgbF(*color[:3])
    definition = resolve(getattr(scene, "hatch_patterns", None),
                         hatch.pattern)
    if hatch.pattern == "solid" or (definition and definition.solid):
        from PySide6.QtGui import QPainterPath
        path = QPainterPath()
        path.setFillRule(Qt.OddEvenFill)      # the holes stay unpainted
        for poly in polys:
            path.addPolygon(poly)
            path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(SOLID_FILL if color is None else ink)
        painter.drawPath(path)
        painter.setBrush(QColor(0, 0, 0, 0))
        return
    painter.setPen(QPen(ink, max(0.15 * k, 1.0)))
    painter.setBrush(QColor(0, 0, 0, 0))
    segs, dots = fill_segments(rings, definition, hatch.pattern, hatch.angle,
                               hatch.spacing, limit=MAX_PAPER_SEGMENTS,
                               dots=True)
    for a, b in segs:
        _line(painter, to_dev, a, b)
    if dots:
        # a dot filled, not a circle a pixel across drawn as lines
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        smallest = 1.5 / max(k, 1e-6)     # a pixel and a half, on screen
        for centre, radius in dots:
            painter.drawPolygon(QPolygonF(
                [QPointF(*to_dev(x, y)) for x, y in dot_polygon(
                    centre, max(radius, smallest))]))
        painter.setBrush(QColor(0, 0, 0, 0))


def draw_lin_dim(painter, to_dev, k, dim, scene=None):
    parts = lin_dim_parts(dim, scene)
    if parts is None:
        return
    segs, (mx, my, height, text) = parts
    _draw_parts(painter, to_dev, k, (segs, []), scene,
                QPen(DIM_INK, max(0.18 * k, 1.0)))
    font = _lettering(k, height, scene)
    painter.setFont(font)
    tx, ty = to_dev(mx, my)
    if letters_capitals(scene):
        # centred on the dimension line, however long the text runs
        shift = round(QFontMetricsF(font).horizontalAdvance(text) / 2)
    else:
        shift = len(text) * int(k)      # where a drawing from before had it
    painter.drawText(int(tx) - shift, int(ty), text)


def draw_radial_dim(painter, to_dev, k, dim, scene=None):
    parts = radial_dim_parts(dim, scene)
    if parts is not None:
        _draw_parts(painter, to_dev, k, parts, scene,
                    QPen(DIM_INK, max(0.18 * k, 1.0)))


def draw_angular_dim(painter, to_dev, k, dim, scene=None):
    _draw_parts(painter, to_dev, k, angular_dim_parts(dim), scene,
                QPen(DIM_INK, max(0.18 * k, 1.0)))


TITLE_FIELDS = ("project", "title", "author", "date", "scale", "sheet")


def title_block_parts(layout, sheet_index=1, sheet_count=1, scene=None):
    """The title block as (frame, rules, texts) in paper mm, or None.
    frame is (x, y, w, h), rules are ((x, y), (x, y)) and texts are
    (x, baseline y, em height mm, text), for the print and the DXF alike."""
    tb = layout.title_block
    if not tb:
        return None
    import datetime
    fields = dict(tb.get("fields", {}))
    fields.setdefault("date", datetime.date.today().isoformat())
    fields.setdefault("sheet", f"{sheet_index} / {sheet_count}")
    if not fields.get("scale") and layout.details:
        fields["scale"] = layout.details[0].scale_text(
            scene.units if scene is not None else "mm")

    w, h = 92.0, 26.0
    m = layout.margin
    x0 = layout.paper_w - m - w
    y0 = m
    # rows: project (big), title, then author/date/scale/sheet grid
    rules = [((x0, y0 + h - 8), (x0 + w, y0 + h - 8)),
             ((x0, y0 + h - 15), (x0 + w, y0 + h - 15)),
             ((x0 + w / 2, y0), (x0 + w / 2, y0 + h - 15))]
    # Baselines sit a fixed lift above the rule under each row, so the
    # glyphs land inside their cell.  Measured from the row's own bottom
    # rather than the block's top, which put the project name through the
    # frame and struck the title through with the rule below it.
    texts = [
        (x0 + 2, y0 + h - 8 + 2.2, 4.2, fields.get("project", "")),
        (x0 + 2, y0 + h - 15 + 2.0, 3.4, fields.get("title", "")),
        (x0 + 2, y0 + 7.5, 2.6, f"drawn: {fields.get('author', '')}"),
        (x0 + 2, y0 + 2.5, 2.6, f"date: {fields.get('date', '')}"),
        (x0 + w / 2 + 2, y0 + 7.5, 2.6, f"scale: {fields.get('scale', '')}"),
        (x0 + w / 2 + 2, y0 + 2.5, 2.6, f"sheet: {fields.get('sheet', '')}"),
    ]
    return (x0, y0, w, h), rules, texts


def draw_title_block(painter, to_dev, k, layout, sheet_index=1,
                     sheet_count=1, scene=None):
    parts = title_block_parts(layout, sheet_index, sheet_count, scene)
    if parts is None:
        return
    (x0, y0, w, h), rules, texts = parts
    painter.setPen(QPen(INK, max(0.3 * k, 1.2)))
    painter.setBrush(QColor(255, 255, 255, 235))
    painter.drawRect(int(to_dev(x0, y0 + h)[0]), int(to_dev(x0, y0 + h)[1]),
                     int(w * k), int(h * k))
    painter.setBrush(QColor(0, 0, 0, 0))
    for a, b in rules:
        _line(painter, to_dev, a, b)
    painter.setPen(QPen(INK))
    for x, y, em, text in texts:
        painter.setFont(_font(k, em))
        painter.drawText(int(to_dev(x, y)[0]), int(to_dev(x, y)[1]), text)


def scale_bar_parts(x, y, scale_denom, scene=None):
    """A scale bar as (segments, texts): five (x, y, w, h, filled) boxes
    of a round model length, and its (x, baseline y, em mm, text) labels."""
    # pick a nice model length per segment ~ 10mm of paper
    target_model = 10.0 * scale_denom
    mag = 10 ** math.floor(math.log10(max(target_model, 1e-9)))
    for mult in (1, 2, 5, 10):
        if mag * mult >= target_model:
            seg_model = mag * mult
            break
    else:
        seg_model = mag * 10
    seg_mm = seg_model / scale_denom
    segments = [(x + i * seg_mm, y, seg_mm, 1.8, i % 2 == 0)
                for i in range(5)]
    # The bar occupies y..y+1.8, so a baseline at y draws the labels through
    # it: the leading digit of the total disappeared into the last black
    # segment and the "0" vanished under the first.  They go below the bar.
    label_y = y - 1.0
    total = 5 * seg_model
    text = scene.format_length(total) if scene else f"{total:g}"
    texts = [(x, label_y, 2.4, "0"), (x + 5 * seg_mm, label_y, 2.4, text)]
    return segments, texts


def draw_scale_bar(painter, to_dev, k, x, y, scale_denom, scene=None):
    """A labelled scale bar: five segments of a round model length."""
    segments, texts = scale_bar_parts(x, y, scale_denom, scene)
    painter.setPen(QPen(INK, max(0.25 * k, 1.0)))
    for x0, y0, w, h, filled in segments:
        painter.setBrush(INK if filled else QColor(255, 255, 255))
        painter.drawRect(int(to_dev(x0, y0 + h)[0]),
                         int(to_dev(x0, y0 + h)[1]),
                         int(w * k), int(h * k))
    painter.setBrush(QColor(0, 0, 0, 0))
    painter.setFont(_font(k, 2.4))
    for tx, ty, _em, text in texts:
        painter.drawText(int(to_dev(tx, ty)[0]), int(to_dev(tx, ty)[1]),
                         text)


def revision_table_parts(layout):
    """The revision table as (frame, rules, texts) like the title block,
    or None when the sheet has no revisions."""
    revs = getattr(layout, "revisions", [])
    if not revs:
        return None
    w, row_h = 92.0, 5.0
    m = layout.margin
    x0 = layout.paper_w - m - w
    y0 = m + 26.0 + 2.0                      # sits above the title block
    h = row_h * (len(revs) + 1)
    cols = (2.0, 14.0, 34.0)
    header = ("rev", "date", "description")
    rules, texts = [], []
    for row, cells in enumerate([header] + [tuple(map(str, r[:3]))
                                            for r in revs]):
        yy = y0 + h - row_h * (row + 1) + 1.2
        if row:
            rules.append(((x0, y0 + h - row_h * row),
                          (x0 + w, y0 + h - row_h * row)))
        for cx, text in zip(cols, cells):
            texts.append((x0 + cx, yy, 2.4, text))
    return (x0, y0, w, h), rules, texts


def draw_revision_table(painter, to_dev, k, layout):
    parts = revision_table_parts(layout)
    if parts is None:
        return
    (x0, y0, w, h), rules, texts = parts
    painter.setPen(QPen(INK, max(0.25 * k, 1.0)))
    painter.setBrush(QColor(255, 255, 255, 235))
    painter.drawRect(int(to_dev(x0, y0 + h)[0]), int(to_dev(x0, y0 + h)[1]),
                     int(w * k), int(h * k))
    painter.setBrush(QColor(0, 0, 0, 0))
    for a, b in rules:
        _line(painter, to_dev, a, b)
    painter.setFont(_font(k, 2.4))
    for x, y, _em, text in texts:
        painter.drawText(int(to_dev(x, y)[0]), int(to_dev(x, y)[1]), text)


def draw_all(painter, to_dev, k, layout, scene=None, sheet_index=1,
             sheet_count=1, faded=False):
    """Every annotation for one layout, in drawing order.

    `faded` draws what `lock` has locked faded out, which the screen wants
    and a print does not: on paper a locked note is a note like any other.
    """
    resolve_associative(layout)
    for draw, pool in ((draw_hatch, layout.hatches),
                       (draw_note, layout.notes),
                       (draw_leader, layout.leaders),
                       (draw_lin_dim, layout.dims),
                       (draw_radial_dim, layout.rdims),
                       (draw_angular_dim, layout.adims)):
        for item in pool:
            if faded and item.item_locked:
                painter.save()
                painter.setOpacity(LOCKED_OPACITY)
                draw(painter, to_dev, k, item, scene)
                painter.restore()
            else:
                draw(painter, to_dev, k, item, scene)
    draw_title_block(painter, to_dev, k, layout, sheet_index, sheet_count,
                     scene)
    draw_revision_table(painter, to_dev, k, layout)
    for bar in getattr(layout, "scale_bars", []):
        draw_scale_bar(painter, to_dev, k, bar[0], bar[1], bar[2], scene)
