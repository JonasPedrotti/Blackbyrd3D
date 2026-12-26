"""Vector toolbar icons drawn with QPainter — no asset files needed."""

from __future__ import annotations

import functools
import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QIcon, QIconEngine, QPainter, QPainterPath,
    QPainterPathStroker, QPen, QPixmap, QPolygonF, QTransform,
)

_STROKE = QColor("#c8c9cc")
_FILL = QColor(200, 201, 204, 70)
_ACCENT = QColor("#e6bd67")
_FADED = QColor(200, 201, 204, 75)   # what a command takes away

SIZE = 22
_SCALE = 2  # draw at 2x for crisp hidpi


def _painter(pix: QPixmap) -> QPainter:
    p = QPainter(pix)
    _ready(p, 1.7)
    return p


def _ready(p: QPainter, width: float):
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(_STROKE, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)


class _Drawn(QIconEngine):
    """An icon drawn afresh at whatever size it is shown, from the drawer
    that makes it: as sharp in a 4K toolbar, or on a canvas zoomed in
    three times, as at the size it was drawn for."""

    def __init__(self, drawer, box: float, width: float):
        super().__init__()
        self.drawer, self.box, self.width = drawer, box, width

    def paint(self, painter, rect, mode, state):
        painter.save()
        side = min(rect.width(), rect.height())
        painter.translate(rect.x() + (rect.width() - side) / 2,
                          rect.y() + (rect.height() - side) / 2)
        painter.scale(side / self.box, side / self.box)
        if mode == QIcon.Mode.Disabled:
            painter.setOpacity(painter.opacity() * 0.4)
        _ready(painter, self.width)
        self.drawer(painter)
        painter.restore()

    def scaledPixmap(self, size, mode, state, scale):
        pix = QPixmap(size * scale)
        pix.setDevicePixelRatio(scale)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        self.paint(painter, QRect(0, 0, size.width(), size.height()),
                   mode, state)
        painter.end()
        return pix

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def actualSize(self, size, mode, state):
        return size

    def clone(self):
        return _Drawn(self.drawer, self.box, self.width)


def _dot(p: QPainter, x, y, r=1.6, color=_ACCENT):
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(color))
    p.drawEllipse(QPointF(x, y), r, r)
    p.restore()


# each drawer paints into a 22x22 logical box
def _point(p):
    """The crosshair a point is placed with, the point in its gap."""
    for a, b in ((1.5, 5.5), (16.5, 20.5)):
        p.drawLine(QPointF(a, 11), QPointF(b, 11))
        p.drawLine(QPointF(11, a), QPointF(11, b))
    _dot(p, 11, 11, r=3)


def _line(p):
    p.drawLine(4, 18, 18, 4)
    _dot(p, 4, 18)
    _dot(p, 18, 4)


def _polyline(p):
    path = QPainterPath(QPointF(3, 18))
    path.lineTo(8, 6)
    path.lineTo(13, 14)
    path.lineTo(19, 4)
    p.drawPath(path)


def _curve(p):
    path = QPainterPath(QPointF(3, 18))
    path.cubicTo(10, 20, 8, 4, 19, 5)
    p.drawPath(path)
    _dot(p, 3, 18)
    _dot(p, 19, 5)


def _circle(p):
    p.drawEllipse(QRectF(4, 4, 14, 14))


def _arc(p):
    """An arc with its center, and the three picks that make it: center,
    start, end. The radii to its ends faded."""
    c, r = QPointF(5, 17), 13.0
    ends = [QPointF(c.x() + r * math.cos(math.radians(a)),
                    c.y() - r * math.sin(math.radians(a))) for a in (0, 75)]
    p.save()
    pen = QPen(p.pen())
    pen.setColor(_FADED)
    p.setPen(pen)
    for end in ends:
        p.drawLine(c, end)
    p.restore()
    p.drawArc(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 0, 75 * 16)
    for q in (c, *ends):
        _dot(p, q.x(), q.y())


def _rect(p):
    p.drawRect(QRectF(4, 6, 14, 10))
    _dot(p, 4, 16)
    _dot(p, 18, 6)


def _ellipse(p):
    p.drawEllipse(QRectF(2, 6, 18, 10))


def _extrude(p):
    p.drawRect(QRectF(5, 12, 12, 6))
    p.drawLine(11, 10, 11, 3)
    p.drawLine(8, 6, 11, 3)
    p.drawLine(14, 6, 11, 3)


def _faded_path(p, path):
    p.save()
    pen = QPen(p.pen())
    pen.setColor(_FADED)
    p.setPen(pen)
    p.drawPath(path)
    p.restore()


def _ellipse_path(rect):
    path = QPainterPath()
    path.addEllipse(rect)
    return path


def _accent_path(p, path):
    p.save()
    pen = QPen(p.pen())
    pen.setColor(_ACCENT)
    p.setPen(pen)
    p.drawPath(path)
    p.restore()


def _wave(y, amp=2.5):
    path = QPainterPath(QPointF(3, y))
    path.cubicTo(8, y - amp, 14, y + amp, 19, y)
    return path


def _rail(y):
    path = QPainterPath(QPointF(3, y))
    path.cubicTo(9, y, 12, y - 8, 19, y - 8)
    return path


def _band(top, bottom):
    """The surface between two curves running the same way."""
    skin = QPainterPath(top)
    skin.lineTo(bottom.pointAtPercent(1.0))
    skin.connectPath(bottom.toReversed())
    skin.closeSubpath()
    return skin


def _revolve(p):
    """A turned body, its profile in accent: what goes round to make it."""
    right = QPainterPath(QPointF(17, 5.5))
    right.cubicTo(14, 11, 18.5, 14, 15, 18.5)
    left = QPainterPath(QPointF(5, 5.5))
    left.cubicTo(8, 11, 3.5, 14, 7, 18.5)
    top, bottom = QRectF(5, 3.5, 12, 4), QRectF(7, 17, 8, 3)
    body = QPainterPath(right)
    body.lineTo(7, 18.5)
    body.connectPath(left.toReversed())
    body.closeSubpath()
    # filled down to the round of its base, open at the top
    p.fillPath(body.united(_ellipse_path(bottom))
               .subtracted(_ellipse_path(top)), _FILL)
    p.drawPath(left)
    p.drawArc(bottom, 180 * 16, 180 * 16)
    p.drawEllipse(top)
    _accent_path(p, right)


def _loft(p):
    """A surface through curves laid one above the other."""
    skin = QPainterPath(_wave(5))
    skin.lineTo(19, 17)
    skin.cubicTo(14, 19.5, 8, 14.5, 3, 17)
    skin.closeSubpath()
    p.fillPath(skin, _FILL)
    for y in (5, 11, 17):
        p.drawPath(_wave(y))


def _planar(p):
    path = QPainterPath(QPointF(6, 5))
    path.lineTo(18, 5)
    path.lineTo(16, 17)
    path.lineTo(4, 17)
    path.closeSubpath()
    p.fillPath(path, _FILL)
    p.drawPath(path)


_CORNER = 2.2   # corners picked to make a surface


def _thin(p, dashed=False):
    """A lighter line for what was there before, or for a guide."""
    pen = QPen(p.pen())
    pen.setWidthF(pen.widthF() * 0.55)
    if dashed:
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        pen.setDashPattern([3.0, 2.5])
    p.setPen(pen)


def _two_rings():
    a, b = QPainterPath(), QPainterPath()
    a.addEllipse(QPointF(8.5, 13.5), 6, 6)        # lower left
    b.addEllipse(QPointF(13.5, 8.5), 6, 6)        # upper right
    return a, b


def _filled(p, *corners):
    path = QPainterPath(QPointF(*corners[0]))
    for c in corners[1:]:
        path.lineTo(*c)
    path.closeSubpath()
    p.fillPath(path, _FILL)
    p.drawPath(path)


def _plane(p):
    _filled(p, (3, 5.5), (19, 5.5), (19, 16.5), (3, 16.5))
    _dot(p, 3, 16.5, r=_CORNER)
    _dot(p, 19, 5.5, r=_CORNER)


def _plane3pt(p):
    _filled(p, (3, 5.5), (19, 5.5), (19, 16.5), (3, 16.5))
    _dot(p, 3, 16.5, r=_CORNER)
    _dot(p, 19, 16.5, r=_CORNER)
    _dot(p, 19, 5.5, r=_CORNER)


def _srfpt(p):
    corners = ((11, 3), (19, 11), (11, 19), (3, 11))
    _filled(p, *corners)
    for x, y in corners:
        _dot(p, x, y, r=_CORNER)


def _sweep1(p):
    """A profile carried along a rail into a surface."""
    p.fillPath(_band(_rail(11), _rail(19)), _FILL)
    p.drawPath(_rail(19))
    _stroke_in(p, _ACCENT, QPointF(3, 11), QPointF(3, 19))


def _sweep2(p):
    """A profile carried along two rails into a surface."""
    p.fillPath(_band(_rail(11), _rail(19)), _FILL)
    p.drawPath(_rail(11))
    p.drawPath(_rail(19))
    _stroke_in(p, _ACCENT, QPointF(3, 11), QPointF(3, 19))


def _box(p):
    outline = QPainterPath(QPointF(4, 8))
    for c in ((8, 4), (18, 4), (18, 14), (14, 18), (4, 18)):
        outline.lineTo(*c)
    outline.closeSubpath()
    p.fillPath(outline, _FILL)
    p.drawRect(QRectF(4, 8, 10, 10))
    p.drawLine(4, 8, 8, 4)
    p.drawLine(14, 8, 18, 4)
    p.drawLine(14, 18, 18, 14)
    p.drawLine(8, 4, 18, 4)
    p.drawLine(18, 4, 18, 14)


def _sphere(p):
    """A ball and the near half of its equator."""
    p.fillPath(_ellipse_path(QRectF(3, 3, 16, 16)), _FILL)
    p.drawEllipse(QRectF(3, 3, 16, 16))
    p.save()
    pen = QPen(p.pen())
    pen.setColor(_FADED)
    p.setPen(pen)
    p.drawArc(QRectF(3, 8.5, 16, 5), 180 * 16, 180 * 16)
    p.restore()


def _cylinder(p):
    top, bottom = QRectF(6, 3, 10, 5.5), QRectF(6, 13.5, 10, 5.5)
    outline = QPainterPath(QPointF(6, 5.75))
    outline.arcTo(top, 180, -180)
    outline.lineTo(16, 16.25)
    outline.arcTo(bottom, 0, -180)
    outline.closeSubpath()
    p.fillPath(outline, _FILL)
    p.drawEllipse(top)
    p.drawLine(QPointF(6, 5.75), QPointF(6, 16.25))
    p.drawLine(QPointF(16, 5.75), QPointF(16, 16.25))
    p.drawArc(bottom, 180 * 16, 180 * 16)


def _torus(p):
    p.drawEllipse(QRectF(3, 6, 16, 10))
    p.drawEllipse(QRectF(8, 9.2, 6, 3.6))


def _move(p):
    p.drawLine(11, 4, 11, 18)
    p.drawLine(4, 11, 18, 11)
    for (a, b, c) in [((11, 4), (9, 6), (13, 6)), ((11, 18), (9, 16), (13, 16)),
                      ((4, 11), (6, 9), (6, 13)), ((18, 11), (16, 9), (16, 13))]:
        p.drawLine(*a, *b)
        p.drawLine(*a, *c)


def _copy(p):
    p.drawRect(QRectF(7, 7, 11, 11))
    p.save()
    pen = QPen(_STROKE, 1.4, Qt.PenStyle.DashLine)
    p.setPen(pen)
    p.drawRect(QRectF(4, 4, 11, 11))
    p.restore()


def _rotate(p):
    """A turn round the center, the head where the turn ends."""
    c, r, end = QPointF(11, 11), 6.5, math.radians(40)
    p.drawArc(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 40 * 16, 250 * 16)
    tip = QPointF(c.x() + r * math.cos(end), c.y() - r * math.sin(end))
    # the arc is drawn the other way round, so it arrives here clockwise;
    # the head leans back against the turn by as much as leaves both of its
    # ends the same distance off the circle
    back = math.atan2(-math.cos(end), -math.sin(end)) - 0.237
    for side in (-0.6, 0.6):
        p.drawLine(tip, QPointF(tip.x() + 3.6 * math.cos(back + side),
                                tip.y() + 3.6 * math.sin(back + side)))
    _dot(p, 11, 11, 1.4)


def _scale(p):
    front = QPainterPath()
    front.addRect(QRectF(8, 4, 10, 10))
    # the small square behind: drawn only where the large one is not
    behind = QPainterPath()
    behind.addRect(QRectF(0, 0, SIZE, SIZE))
    p.save()
    p.setClipPath(behind.subtracted(front))
    p.drawRect(QRectF(4, 12, 6, 6))
    p.restore()
    p.fillPath(front, _FILL)
    p.drawPath(front)


def _orient(p):
    """A shape taken from where its two points were to where they go."""
    # the same square twice: where it was, and turned a twelfth of the way
    # round to where it goes, laid out in a unit square and fitted to the box
    t = math.radians(-30)
    u, v = (math.cos(t), math.sin(t)), (math.sin(t), -math.cos(t))
    ref = [(0, 1), (1, 1), (1, 0), (0, 0)]
    a = (0.7, 0.5)
    target = [a, (a[0] + u[0], a[1] + u[1]),
              (a[0] + u[0] + v[0], a[1] + u[1] + v[1]), (a[0] + v[0], a[1] + v[1])]
    xs = [x for x, _ in ref + target]
    ys = [y for _, y in ref + target]
    k = 17.0 / max(max(xs) - min(xs), max(ys) - min(ys))
    ox = 11 - k * (max(xs) + min(xs)) / 2
    oy = 11 - k * (max(ys) + min(ys)) / 2

    def at(pt):
        return QPointF(ox + k * pt[0], oy + k * (pt[1] + 1) - k)

    shape = QPainterPath(at(target[0]))
    for c in target[1:]:
        shape.lineTo(at(c))
    shape.closeSubpath()
    # behind it: drawn only where the turned square is not
    behind = QPainterPath()
    behind.addRect(QRectF(0, 0, SIZE, SIZE))
    p.save()
    p.setClipPath(behind.subtracted(shape))
    pen = p.pen()
    pen.setWidthF(pen.widthF() * 0.55)
    p.setPen(pen)
    p.drawPolygon([at(c) for c in ref])
    p.restore()
    p.fillPath(shape, _FILL)
    p.drawPath(shape)
    for c in (ref[0], ref[1], target[0], target[1]):
        q = at(c)
        _dot(p, q.x(), q.y())


def _setpt(p):
    """A point dropped onto the level it is set to."""
    p.drawLine(QPointF(11, 3), QPointF(11, 13))
    head = QPainterPath(QPointF(7.8, 9.8))
    head.lineTo(QPointF(11, 13))
    head.lineTo(QPointF(14.2, 9.8))
    p.drawPath(head)
    p.drawLine(QPointF(3, 18), QPointF(19, 18))
    _dot(p, 11, 18, 2.2)


def _mirror(p):
    """A shape, and its mirror image across the dashed line."""
    p.save()
    _thin(p, dashed=True)
    p.drawLine(QPointF(11, 2), QPointF(11, 20))
    p.restore()
    p.save()
    _thin(p)
    p.drawPolygon([QPointF(8.5, 5), QPointF(8.5, 17), QPointF(2.5, 17)])
    p.restore()
    _filled(p, (13.5, 5), (13.5, 17), (19.5, 17))


def _booleansplit(p):
    """Every piece the two solids cut each other into, kept and apart."""
    a, b = _two_rings()
    lens = a.intersected(b)
    # a band round the middle piece, taken off the outer two: the cut
    # opened up so the pieces read as apart
    stroker = QPainterPathStroker()
    stroker.setWidth(4.2)
    gap = stroker.createStroke(lens).united(lens)
    whole = QPainterPath()
    whole.addRect(QRectF(0, 0, SIZE, SIZE))
    for ring, other in ((a, b), (b, a)):
        p.fillPath(ring.subtracted(gap), _FILL)
        p.save()
        p.setClipPath(whole.subtracted(other.united(gap)))
        p.drawPath(ring)            # its own rim only, no line along the cut
        p.restore()
    p.fillPath(lens, _FILL)
    p.drawPath(lens)


def _union(p):
    """Two solids made one: the whole outline kept."""
    a, b = _two_rings()
    both = a.united(b)
    p.fillPath(both, _FILL)
    p.drawPath(both)


def _difference(p):
    """The second solid taken out of the first, the part taken faded."""
    a, b = _two_rings()
    kept = a.subtracted(b)
    _faded_path(p, b.subtracted(a))
    p.fillPath(kept, _FILL)
    p.drawPath(kept)


def _intersection(p):
    """Only where the two solids overlap; the rest faded."""
    a, b = _two_rings()
    lens = a.intersected(b)
    _faded_path(p, a.united(b))
    p.fillPath(lens, _FILL)
    p.drawPath(lens)


def _gold_x(p, arm, width):
    pen = QPen(_ACCENT, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.save()
    p.setPen(pen)
    p.drawLine(QPointF(11 - arm, 11 - arm), QPointF(11 + arm, 11 + arm))
    p.drawLine(QPointF(11 + arm, 11 - arm), QPointF(11 - arm, 11 + arm))
    p.restore()


# Join and Explode are the same four lines from the corners and a gold X in
# the middle: the lines run into it, or are blown back from it.
_SPOKES = ((-1, -1), (1, -1), (-1, 1), (1, 1))


def _join(p):
    for dx, dy in _SPOKES:
        p.drawLine(QPointF(11 + 7 * dx, 11 + 7 * dy), QPointF(11, 11))
    _gold_x(p, 2, 3.4)


def _delete(p):
    p.save()
    pen = QPen(QColor("#c95f5f"), 2.0)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawLine(6, 6, 16, 16)
    p.drawLine(16, 6, 6, 16)
    p.restore()


def _stroke_in(p, color, a, b):
    p.save()
    pen = QPen(p.pen())
    pen.setColor(color)
    p.setPen(pen)
    p.drawLine(a, b)
    p.restore()


def _cutter(p):
    """The edge Trim and Split cut along, in accent."""
    _stroke_in(p, _ACCENT, QPointF(7, 20), QPointF(15, 3))


def _trim(p):
    """A line crossed by the edge that cuts it, the part cut off faded."""
    p.drawLine(QPointF(2.5, 8), QPointF(11, 11.6))
    _stroke_in(p, _FADED, QPointF(11, 11.6), QPointF(19.5, 15.2))
    _cutter(p)


def _split(p):
    """The same line parted where the edge crosses it: two pieces kept."""
    p.drawLine(QPointF(2.5, 8), QPointF(6.86, 9.85))
    p.drawLine(QPointF(15.14, 13.35), QPointF(19.5, 15.2))
    _cutter(p)


def _offset(p):
    """A curve and its copy set off at a distance, the copy in accent."""
    p.drawArc(QRectF(8, 8, 24, 24), 90 * 16, 90 * 16)
    p.save()
    pen = QPen(p.pen())
    pen.setColor(_ACCENT)
    p.setPen(pen)
    p.drawArc(QRectF(2.5, 2.5, 35, 35), 90 * 16, 90 * 16)
    p.restore()


def _fillet(p):
    p.drawLine(4, 18, 4, 9)
    p.drawLine(9, 4, 18, 4)
    path = QPainterPath(QPointF(4, 9))
    path.quadTo(4, 4, 9, 4)
    p.save()
    p.setPen(QPen(_ACCENT, 1.7))
    p.drawPath(path)
    p.restore()


def _chamfer(p):
    p.drawLine(4, 18, 4, 9)
    p.drawLine(9, 4, 18, 4)
    p.save()
    pen = QPen(_ACCENT, 1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawLine(4, 9, 9, 4)
    p.restore()


def _explode(p):
    for dx, dy in _SPOKES:
        p.drawLine(QPointF(11 + 4.2 * dx, 11 + 4.2 * dy),
                   QPointF(11 + 8 * dx, 11 + 8 * dy))
    _gold_x(p, 1.6, 2.2)


def _mesh(p):
    path = QPainterPath(QPointF(4, 17))
    path.lineTo(9, 5)
    path.lineTo(18, 7)
    path.lineTo(16, 18)
    path.closeSubpath()
    p.fillPath(path, _FILL)
    p.drawPath(path)
    p.drawLine(9, 5, 16, 18)
    p.drawLine(4, 17, 13, 12)
    p.drawLine(13, 12, 18, 7)


def _vector(p):
    p.drawLine(4, 18, 17, 5)
    p.drawLine(18, 4, 11, 5)
    p.drawLine(18, 4, 17, 11)
    _dot(p, 4, 18)


def _distance(p):
    # two points and the measure between them, ticked at its ends
    p.save()
    p.setPen(QPen(_ACCENT, 1.4, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(4, 8), QPointF(18, 8))
    p.drawLine(QPointF(4, 5), QPointF(4, 11))
    p.drawLine(QPointF(18, 5), QPointF(18, 11))
    p.restore()
    _dot(p, 4, 16, r=2.0)
    _dot(p, 18, 16, r=2.0)


def _dim(p):
    """A dimension line run past its ends, each end struck with an
    architect's slash."""
    p.drawLine(QPointF(1.5, 11), QPointF(20.5, 11))
    p.save()
    p.setPen(QPen(_ACCENT, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for x in (6, 16):
        p.drawLine(QPointF(x - 2.6, 16), QPointF(x + 2.6, 6))
    p.restore()


def _dimdiameter(p):
    """The diameter sign: a circle struck through, past its edge, in
    gold."""
    p.drawEllipse(QPointF(11, 11), 7, 7)
    p.save()
    p.setPen(QPen(_ACCENT, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(3.5, 18.5), QPointF(18.5, 3.5))
    p.restore()


def _dimangle(p):
    """Two lines from a corner, the gold arc of the angle between them."""
    o = QPointF(3, 19)
    t = math.radians(55)
    p.drawLine(o, QPointF(20, 19))
    p.drawLine(o, QPointF(3 + 17 * math.cos(t), 19 - 17 * math.sin(t)))
    r = 11.0
    # flat ends that stop at the white lines' edges, half their width in
    inset = math.degrees(p.pen().widthF() / 2 / r)
    p.save()
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(_ACCENT, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
    p.drawArc(QRectF(o.x() - r, o.y() - r, 2 * r, 2 * r),
              round(inset * 16), round((55 - 2 * inset) * 16))
    p.restore()


def _list_item(p):
    # three rows of a list, the middle one the item taken
    for y in (6, 11, 16):
        p.drawLine(8, y, 18, y)
        _dot(p, 4.5, y, r=1.2, color=_STROKE)
    _dot(p, 4.5, 11, r=2.2)


def _list_remove(p):
    # three rows of a list, the middle one crossed out
    for y in (6, 11, 16):
        p.drawLine(8, y, 18, y)
        _dot(p, 4.5, y, r=1.2, color=_STROKE)
    p.save()
    p.setPen(QPen(_ACCENT, 1.7, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap))
    p.drawLine(2.5, 9, 6.5, 13)
    p.drawLine(6.5, 9, 2.5, 13)
    p.restore()


def _merge(p):
    # two streams flowing together into one
    p.drawLine(QPointF(3, 5), QPointF(11, 11))
    p.drawLine(QPointF(3, 17), QPointF(11, 11))
    p.drawLine(QPointF(11, 11), QPointF(19, 11))
    _dot(p, 3, 5, r=1.6, color=_STROKE)
    _dot(p, 3, 17, r=1.6, color=_STROKE)
    _dot(p, 19, 11, r=2.2)


def _weave(p):
    # two streams come in as Merge's do, cross, and braid into one
    p.save()
    p.setBrush(Qt.BrushStyle.NoBrush)    # a node's fill would close the curves
    for sign in (1, -1):
        path = QPainterPath(QPointF(3, 11 - 6 * sign))
        path.cubicTo(QPointF(6, 11 - 3.75 * sign), QPointF(9, 11 + 2.5 * sign),
                     QPointF(11.5, 11 + 2.5 * sign))
        path.cubicTo(QPointF(13.5, 11 + 2.5 * sign), QPointF(14, 11),
                     QPointF(16, 11))
        p.drawPath(path)
    p.restore()
    p.drawLine(QPointF(16, 11), QPointF(19, 11))
    _dot(p, 3, 5, r=1.6, color=_STROKE)
    _dot(p, 3, 17, r=1.6, color=_STROKE)
    _dot(p, 19, 11, r=2.2)


def _toggle(p):
    # a switch, its knob over to one side
    p.drawRoundedRect(QRectF(3, 7, 16, 8), 4, 4)
    _dot(p, 15, 11, r=2.6)


def _custom_preview(p):
    # an eye, its iris in a colour of its own
    path = QPainterPath(QPointF(2, 11))
    path.quadTo(11, 2, 20, 11)
    path.quadTo(11, 20, 2, 11)
    p.drawPath(path)
    p.save()
    p.setBrush(_ACCENT)
    p.drawEllipse(QPointF(11, 11), 3.4, 3.4)
    p.restore()


def _pipeline(p):
    # a funnel the model's objects pour through
    path = QPainterPath(QPointF(3, 5))
    path.lineTo(19, 5)
    path.lineTo(13, 12)
    path.lineTo(13, 18)
    path.lineTo(9, 18)
    path.lineTo(9, 12)
    path.closeSubpath()
    p.fillPath(path, _FILL)
    p.drawPath(path)
    for x in (7, 11, 15):
        _dot(p, x, 2.5, r=1.2)


def _panel(p):
    # a note with lines of text on it
    p.drawRoundedRect(QRectF(3, 3, 16, 16), 2, 2)
    for y in (8, 11.5, 15):
        p.drawLine(QPointF(6.5, y), QPointF(15.5, y))
    _dot(p, 6.5, 8, r=1.3)


def _delaunay(p):
    # a few points joined into triangles
    pts = [(4, 17), (11, 4), (18, 15), (11, 12), (16, 6)]
    for a, b in ((0, 1), (1, 4), (4, 2), (2, 0), (0, 3), (1, 3), (3, 2),
                 (3, 4)):
        p.drawLine(QPointF(*pts[a]), QPointF(*pts[b]))
    for x, y in pts:
        _dot(p, x, y, r=1.5)


def _wyrm(p):
    # one output fanning out into three wires, as on Wyrm's canvas: each
    # leaves level and arrives level, an S from the output to its input
    start = QPointF(4, 18)
    for y in (4.5, 10, 15.5):
        wire = QPainterPath(start)
        wire.cubicTo(QPointF(11, 18), QPointF(11, y), QPointF(18, y))
        p.drawPath(wire)
    for y in (4.5, 10, 15.5):
        _dot(p, 18, y, r=2.1)
    _dot(p, 4, 18, r=2.1)


def _points(p):
    path = QPainterPath(QPointF(3, 17))
    path.cubicTo(8, 8, 14, 8, 19, 15)
    p.drawPath(path)
    p.save()
    p.setPen(QPen(_STROKE, 1.0, Qt.PenStyle.DashLine))
    p.drawLine(3, 17, 8, 6)
    p.drawLine(8, 6, 15, 6)
    p.drawLine(15, 6, 19, 15)
    p.restore()
    _dot(p, 3, 17)
    _dot(p, 8, 6)
    _dot(p, 15, 6)
    _dot(p, 19, 15)


def _text(p):
    """A filled T in the dotted frame picked text is drawn with."""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(_STROKE))
    p.drawRect(QRectF(6, 6, 10, 2.4))
    p.drawRect(QRectF(9.8, 6, 2.4, 11))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(_ACCENT, 1.1, Qt.PenStyle.DotLine))
    p.drawRect(QRectF(3, 3.5, 16, 16))
    p.restore()


# -- view strip: the camera and what is in sight ---------------------------

def _arrowhead(p, tip, back, size=3.6):
    """Two barbs at `tip`, for a stroke arriving there from `back`."""
    dx, dy = tip[0] - back[0], tip[1] - back[1]
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    for turn in (0.55, -0.55):
        c, s = math.cos(turn), math.sin(turn)
        bx, by = ux * c - uy * s, ux * s + uy * c
        p.drawLine(QPointF(*tip), QPointF(tip[0] - bx * size,
                                          tip[1] - by * size))


def _corners(p, reach=4):
    """The four corners of a view, framing what is inside it."""
    for x, y, sx, sy in ((2, 2, 1, 1), (20, 2, -1, 1),
                         (2, 20, 1, -1), (20, 20, -1, -1)):
        p.drawPolyline([QPointF(x, y + sy * reach), QPointF(x, y),
                        QPointF(x + sx * reach, y)])


def _view_arrow(p):
    arrow = QPainterPath(QPointF(19, 9))
    arrow.quadTo(11, -1.5, 3, 9)
    p.drawPath(arrow)
    _arrowhead(p, (3, 9), (5.2, 5.2), 3.8)


def _undoview(p):
    _view_arrow(p)
    _magnifier(p, 11, 13, 4.2, 6.5)


def _redoview(p):
    p.save()
    p.translate(SIZE, 0)
    p.scale(-1, 1)
    _view_arrow(p)
    p.restore()
    _magnifier(p, 11, 13, 4.2, 6.5)


def _magnifier(p, cx, cy, r, reach):
    p.drawEllipse(QPointF(cx, cy), r, r)
    k = r / math.sqrt(2)
    p.drawLine(QPointF(cx + k, cy + k), QPointF(cx + reach, cy + reach))


def _zoomextents(p):
    _corners(p)
    _magnifier(p, 10, 10, 4.2, 6.5)


def _zoomselected(p):
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(_ACCENT))
    p.drawRect(QRectF(6.8, 6.8, 4.4, 4.4))
    p.restore()
    _magnifier(p, 9, 9, 6, 10)


def _halved(p, path):
    """Fill `path` solid above the diagonal through its middle and leave it
    empty below, then outline it: what stays in play, the way Rhino's
    isolate marks it."""
    box = path.boundingRect()
    upper = QPainterPath(box.topLeft())
    upper.lineTo(box.topRight())
    upper.lineTo(box.bottomLeft())
    upper.closeSubpath()
    p.save()
    p.setClipPath(path)
    p.fillPath(upper, _ACCENT)
    p.restore()
    p.drawPath(path)


def _bulb():
    bulb = QPainterPath(QPointF(8, 15))
    bulb.cubicTo(8, 13, 4, 11.8, 4, 8.5)
    bulb.arcTo(QRectF(4, 1.5, 14, 14), 180, -180)
    bulb.cubicTo(18, 11.8, 14, 13, 14, 15)
    bulb.closeSubpath()
    return bulb


def _socket(p):
    socket = QPainterPath(QPointF(8, 15))
    socket.lineTo(14, 15)
    socket.lineTo(12.9, 19)
    socket.quadTo(11, 20.6, 9.1, 19)
    socket.closeSubpath()
    p.drawPath(socket)


def _hide(p):
    p.drawPath(_bulb())
    _socket(p)


def _isolate(p):
    _halved(p, _bulb())
    _socket(p)


def _shackle(p):
    shackle = QPainterPath(QPointF(7, 10))
    shackle.lineTo(7, 7)
    shackle.arcTo(QRectF(7, 3, 8, 8), 180, -180)
    shackle.lineTo(15, 10)
    p.drawPath(shackle)


def _body():
    body = QPainterPath()
    body.addRoundedRect(QRectF(4, 10, 14, 10), 2, 2)
    return body


def _lock(p):
    _shackle(p)
    p.drawPath(_body())


def _lockother(p):
    _shackle(p)
    _halved(p, _body())


def _sign(p, *strokes):
    # a sign of arithmetic in a round badge, the badge in the accent
    p.save()
    p.setBrush(_FILL)
    p.drawEllipse(QPointF(11, 11), 8.5, 8.5)
    p.setPen(QPen(_ACCENT, 2.0, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap))
    for x0, y0, x1, y1 in strokes:
        p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
    p.restore()


def _addition(p):
    _sign(p, (7, 11, 15, 11), (11, 7, 11, 15))


def _subtraction(p):
    _sign(p, (7, 11, 15, 11))


def _multiplication(p):
    _sign(p, (8, 8, 14, 14), (14, 8, 8, 14))


def _division(p):
    _sign(p, (7, 11, 15, 11))
    _dot(p, 11, 7.3, r=1.3)
    _dot(p, 11, 14.7, r=1.3)


def _series(p):
    # bars that each stand a step taller than the one before
    for i, x in enumerate((4, 9, 14, 19)):
        p.drawLine(QPointF(x, 19), QPointF(x, 15 - 3.5 * i))
        _dot(p, x, 15 - 3.5 * i, r=1.4)


def _range(p):
    # a span from one end to the other, divided into equal steps
    p.drawLine(QPointF(3, 13), QPointF(19, 13))
    for x in (3, 7, 11, 15, 19):
        p.drawLine(QPointF(x, 10), QPointF(x, 16))
    _dot(p, 3, 7, r=1.6)
    _dot(p, 19, 7, r=1.6)


def _random(p):
    # a die, its pips scattered
    p.drawRoundedRect(QRectF(3, 3, 16, 16), 3, 3)
    for x, y in ((7, 7), (15, 7), (11, 11), (7, 15), (15, 15)):
        _dot(p, x, y, r=1.4)


def _unit_drawer(tip):
    """An arrow from the origin along one axis, the others faint behind."""
    def draw(p):
        origin = QPointF(6, 16)
        axes = {"x": QPointF(19, 16), "y": QPointF(14, 8),
                "z": QPointF(6, 3)}
        p.save()
        p.setPen(QPen(_STROKE, 1.0, Qt.PenStyle.DashLine))
        for name, end in axes.items():
            if name != tip:
                p.drawLine(origin, end)
        p.restore()
        end = axes[tip]
        p.drawLine(origin, end)
        d = end - origin
        length = (d.x() ** 2 + d.y() ** 2) ** 0.5
        ux, uy = d.x() / length, d.y() / length
        for k in (1, -1):
            p.drawLine(end, QPointF(end.x() - 4 * ux + 2.5 * k * uy,
                                    end.y() - 4 * uy - 2.5 * k * ux))
        _dot(p, origin.x(), origin.y(), r=1.4)
    return draw


def _round(p):
    # a number and its rounder neighbour, the step between them
    p.drawLine(QPointF(3, 15), QPointF(19, 15))
    for x in (5, 11, 17):
        p.drawLine(QPointF(x, 13), QPointF(x, 17))
    path = QPainterPath(QPointF(8, 15))
    path.cubicTo(QPointF(8, 6), QPointF(11, 6), QPointF(11, 12))
    p.drawPath(path)
    _dot(p, 11, 15, r=1.8)


def _concatenate(p):
    # two pieces of text joined into one
    p.drawRoundedRect(QRectF(2.5, 7, 7.5, 8), 1.5, 1.5)
    p.drawRoundedRect(QRectF(12, 7, 7.5, 8), 1.5, 1.5)
    p.save()
    p.setPen(QPen(_ACCENT, 1.7, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(9, 11), QPointF(13, 11))
    p.restore()


def _text_tag(p):
    # a capital T on a dot, the place it stands
    p.drawLine(QPointF(5, 4), QPointF(17, 4))
    p.drawLine(QPointF(11, 4), QPointF(11, 15))
    _dot(p, 11, 18.5, r=1.8)


def _deconstruct_point(p):
    # a point and the three axes it is measured along
    origin = QPointF(5, 17)
    p.save()
    p.setPen(QPen(_STROKE, 1.0, Qt.PenStyle.DashLine))
    p.drawLine(origin, QPointF(19, 17))
    p.drawLine(origin, QPointF(5, 3))
    p.drawLine(origin, QPointF(14, 9))
    p.restore()
    p.drawLine(QPointF(14, 9), QPointF(14, 17))
    _dot(p, 14, 9, r=2.0)


def _point_on_curve(p):
    path = QPainterPath(QPointF(3, 17))
    path.cubicTo(QPointF(7, 3), QPointF(15, 3), QPointF(19, 15))
    p.drawPath(path)
    p.save()
    p.setPen(QPen(_ACCENT, 1.4, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(11, 6.6), QPointF(17, 6.6))
    p.restore()
    _dot(p, 11, 6.6, r=2.0)


def _divide_curve(p):
    path = QPainterPath(QPointF(3, 17))
    path.cubicTo(QPointF(7, 3), QPointF(15, 3), QPointF(19, 15))
    p.drawPath(path)
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        at = path.pointAtPercent(t)
        _dot(p, at.x(), at.y(), r=1.7)


def _curve_corners(p):
    path = QPainterPath(QPointF(3, 17))
    for x, y in ((7, 5), (13, 14), (19, 4)):
        path.lineTo(QPointF(x, y))
    p.drawPath(path)
    for x, y in ((3, 17), (7, 5), (13, 14), (19, 4)):
        _dot(p, x, y, r=1.8)


def _mesh_edges(p):
    p.save()
    p.setPen(QPen(_ACCENT, 1.0, Qt.PenStyle.DashLine))
    p.drawLine(QPointF(4, 17), QPointF(11, 4))
    p.drawLine(QPointF(11, 4), QPointF(12, 17))
    p.restore()
    p.drawPolygon(QPolygonF([QPointF(4, 17), QPointF(11, 4),
                             QPointF(19, 9), QPointF(12, 17)]))


def _group_shapes(p):
    p.drawEllipse(QPointF(8, 9), 3.2, 3.2)
    p.drawRect(QRectF(11.5, 11, 6, 6))
    p.drawLine(QPointF(5, 17), QPointF(10, 13))


def _group(p):
    # shapes held in one dashed frame
    _group_shapes(p)
    p.save()
    p.setPen(QPen(_ACCENT, 1.3, Qt.PenStyle.DashLine))
    p.drawRoundedRect(QRectF(2.5, 3.5, 17, 16), 3, 3)
    p.restore()


def _ungroup(p):
    # the frame opened, the shapes let out
    _group_shapes(p)
    p.save()
    p.setPen(QPen(_ACCENT, 1.3, Qt.PenStyle.DashLine))
    p.drawLine(QPointF(2.5, 3.5), QPointF(8, 3.5))
    p.drawLine(QPointF(2.5, 3.5), QPointF(2.5, 9))
    p.drawLine(QPointF(19.5, 19.5), QPointF(14, 19.5))
    p.drawLine(QPointF(19.5, 19.5), QPointF(19.5, 14))
    p.restore()


def _contour(p):
    # a hill cut into rings, the way a map draws it
    for rx, ry in ((8.5, 6.5), (5.5, 4), (2.5, 1.8)):
        p.drawEllipse(QPointF(11, 12), rx, ry)
    _dot(p, 11, 12, r=1.2)


def _level(p):
    """A plan level mark: a circle on a cross, two quarters filled."""
    c, r = QPointF(11, 11), 6.5
    box = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(_STROKE))
    for start in (90, 270):
        p.drawPie(box, start * 16, 90 * 16)
    p.restore()
    p.drawEllipse(box)
    p.drawLine(QPointF(1.5, 11), QPointF(20.5, 11))
    p.drawLine(QPointF(11, 1.5), QPointF(11, 20.5))


def _sheet(p, gold):
    """A page with a detail on it, and a gold arrow leaving or entering."""
    p.drawRect(QRectF(2.5, 2.5, 14, 17))
    p.save()
    p.setPen(QPen(_STROKE, 1.2))
    p.drawRect(QRectF(5.5, 5.5, 8, 5))
    p.restore()
    p.save()
    p.setPen(QPen(_ACCENT, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    for a, b in zip(gold[:-1], gold[1:]):
        if a is not None and b is not None:
            p.drawLine(QPointF(*a), QPointF(*b))
    p.restore()


def _savelayout(p):
    _sheet(p, ((9, 15), (20, 15), None, (16.8, 11.8), (20, 15), (16.8, 18.2)))


def _loadlayout(p):
    _sheet(p, ((20, 15), (9, 15), None, (12.2, 11.8), (9, 15), (12.2, 18.2)))


def _detailmove(p):
    """A detail's frame, its content moved by a gold four-way arrow."""
    p.drawRect(QRectF(2, 2, 18, 18))
    p.save()
    p.setPen(QPen(_ACCENT, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        tip = QPointF(11 + 5.6 * dx, 11 + 5.6 * dy)
        p.drawLine(QPointF(11, 11), tip)
        for side in (1, -1):
            p.drawLine(tip, QPointF(tip.x() - 2.1 * dx + 2.1 * side * dy,
                                    tip.y() - 2.1 * dy + 2.1 * side * dx))
    p.restore()


def _scalebar(p):
    """A scale bar in blocks, its ends marked."""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_ACCENT)
    for x in (2, 11):
        p.drawRect(QRectF(x, 11, 4.5, 5))
    p.restore()
    p.drawRect(QRectF(2, 11, 18, 5))
    for x in (2, 11, 20):
        p.drawLine(QPointF(x, 6), QPointF(x, 8))


def _northarrow(p):
    """A circled N with north's gold stroke."""
    p.drawEllipse(QPointF(11, 13), 7.2, 7.2)
    p.save()
    p.setPen(QPen(_STROKE, 1.4))
    p.drawPolyline([QPointF(8.8, 16.6), QPointF(8.8, 10.6),
                    QPointF(13.2, 16.6), QPointF(13.2, 10.6)])
    p.setPen(QPen(_ACCENT, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(11, 1.6), QPointF(11, 8.2))
    p.restore()


def north_arrow_icon(style: str) -> QIcon:
    """How a north arrow of a style looks."""
    from ..core.layout import NorthArrow, north_arrow_parts

    def draw(p):
        circles, lines, fills = north_arrow_parts(
            NorthArrow(x=11, y=9, size=13, style=style))
        for x, y, r in circles:
            p.drawEllipse(QPointF(x, SIZE - y), r, r)
        for a, b in lines:
            p.drawLine(QPointF(a[0], SIZE - a[1]), QPointF(b[0], SIZE - b[1]))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(_STROKE))
        for poly in fills:
            p.drawPolygon([QPointF(x, SIZE - y) for x, y in poly])
    return QIcon(_Drawn(draw, SIZE, 1.2))


def scale_bar_icon(style: str) -> QIcon:
    """How a scale bar of a style looks, as wide as it is."""
    from ..core.layout import ScaleBar, scale_bar_parts
    w, h, k = 46, 14, 3
    pix = QPixmap(w * k, h * k)
    pix.setDevicePixelRatio(k)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setPen(QPen(_STROKE, 1.0))
    boxes, lines, _texts = scale_bar_parts(
        ScaleBar(x=1.5, y=3.5, style=style, divisions=4, length=10.75,
                 height=7, labels="none"))
    for x, y, bw, bh, filled in boxes:
        p.setBrush(QBrush(_STROKE) if filled else Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(x, h - y - bh, bw, bh))
    for (ax, ay), (bx, by) in lines:
        p.drawLine(QPointF(ax, h - ay), QPointF(bx, h - by))
    p.end()
    return QIcon(pix)


def _walls(p, outline, walls):
    """A part seen from the side, its walls drawn thick in their colours."""
    p.fillPath(outline, _FILL)
    p.drawPath(outline)
    for (a, b), color in walls:
        p.save()
        pen = QPen(p.pen())
        pen.setColor(color)
        pen.setWidthF(2.4)
        p.setPen(pen)
        p.drawLine(QPointF(*a), QPointF(*b))
        p.restore()


def _draftangle(p):
    outline = QPainterPath(QPointF(2.5, 19))
    for c in ((7.5, 5), (14.5, 5), (19.5, 19)):
        outline.lineTo(*c)
    outline.closeSubpath()
    _walls(p, outline, ((((2.5, 19), (7.5, 5)), _ACCENT),
                        (((19.5, 19), (14.5, 5)), _ACCENT)))


def _draftanalysis(p):
    outline = QPainterPath(QPointF(2.5, 19))
    for c in ((7.5, 5), (19.5, 5), (14.5, 19)):
        outline.lineTo(*c)
    outline.closeSubpath()
    _walls(p, outline, ((((2.5, 19), (7.5, 5)), QColor("#6cc36c")),
                        (((14.5, 19), (19.5, 5)), QColor("#e0605a"))))


def _torch(p, a, b):
    p.save()
    p.setPen(QPen(_ACCENT, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(*a), QPointF(*b))
    p.restore()


def _leadangle(p):
    """A plate and the tool tipped along it."""
    p.drawLine(QPointF(2.5, 17.5), QPointF(19.5, 17.5))
    _torch(p, (10, 14.5), (5, 3.5))


def _toolangle(p):
    """A plate and the tool standing on it, with its ring, as the paths
    show it."""
    p.drawLine(QPointF(2.5, 18.5), QPointF(19.5, 18.5))
    _torch(p, (11, 15.5), (7.5, 6))
    p.save()
    p.setPen(QPen(_ACCENT, 1.6))
    p.drawEllipse(QPointF(7, 4.6), 3.6, 1.6)
    p.restore()


def _tool(p):
    """A tool hanging down, and the ring where it works below its tip."""
    body = QPainterPath(QPointF(6.5, 2.5))
    for c in ((15.5, 2.5), (15.5, 9), (12.5, 13.5), (9.5, 13.5), (6.5, 9)):
        body.lineTo(*c)
    body.closeSubpath()
    _part(p, body)
    p.save()
    p.setPen(QPen(_ACCENT, 1.6))
    p.drawLine(QPointF(11, 13.5), QPointF(11, 17))
    p.drawEllipse(QPointF(11, 18.2), 4.2, 1.6)
    p.restore()


def _simulate(p):
    """The path, and the tool running along it with a Play mark."""
    p.drawLine(QPointF(2.5, 18.5), QPointF(19.5, 18.5))
    _torch(p, (8, 15.5), (4.5, 6))
    tri = QPainterPath()
    tri.moveTo(QPointF(12, 5))
    tri.lineTo(QPointF(19.5, 9.5))
    tri.lineTo(QPointF(12, 14))
    tri.closeSubpath()
    p.save()
    p.setBrush(QBrush(_ACCENT))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(tri)
    p.restore()


def _path(p):
    """A part with the way a tool runs across it."""
    outline = QPainterPath(QPointF(2.5, 17.5))
    for c in ((8, 6.5), (19.5, 6.5), (14, 17.5)):
        outline.lineTo(*c)
    outline.closeSubpath()
    _part(p, outline)
    p.save()
    p.setPen(QPen(_ACCENT, 2.0, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(6.5, 14.5), QPointF(15, 10))
    _arrowhead(p, (15, 10), (6.5, 14.5), 3.6)
    p.restore()


def _tiltangle(p):
    """A wall standing on a plate and the tool leant into the corner."""
    p.drawLine(QPointF(4, 2.5), QPointF(4, 18))
    p.drawLine(QPointF(4, 18), QPointF(19.5, 18))
    _torch(p, (7.5, 14.5), (17.5, 4.5))


def _part(p, path):
    p.fillPath(path, _FILL)
    p.drawPath(path)


def _arm(hub, angle):
    """An arm of a joint, turned up `angle` about its pin."""
    bar = QPainterPath()
    bar.addRoundedRect(QRectF(0, -2.2, 10, 4.4), 1, 1)
    return QTransform().translate(hub.x(), hub.y()).rotate(-angle).map(bar)


def _arms(p, hub, solid, faded=()):
    """Arms at these angles on a ring with its pin."""
    ring = _ellipse_path(QRectF(hub.x() - 4.2, hub.y() - 4.2, 8.4, 8.4))
    around = QPainterPath()
    around.addRect(QRectF(0, 0, SIZE, SIZE))
    p.save()
    p.setClipPath(around.subtracted(ring))
    for angle in faded:
        _faded_path(p, _arm(hub, angle))
    for angle in solid:
        _part(p, _arm(hub, angle))
    p.restore()
    _part(p, ring)
    _dot(p, hub.x(), hub.y(), r=2.3)


def _mate(p):
    """A part over the face it goes onto, the two that meet in gold."""
    part, under, face = QPainterPath(), QPainterPath(), QPainterPath()
    part.addRoundedRect(QRectF(5, 3, 12, 10.5), 1.5, 1.5)
    _part(p, part)
    under.addRoundedRect(QRectF(4.15, 11.6, 13.7, 2.8), 1, 1)
    p.fillPath(under, _ACCENT)
    face.addRoundedRect(QRectF(1, 17.4, 20, 1.6), 0.8, 0.8)
    p.fillPath(face, _ACCENT)


def _joint(p):
    """Two arms on one pin."""
    _arms(p, QPointF(11, 9.5), (212, -32))


def _slider(p):
    """A carriage on the rail it slides along."""
    block, rail = QPainterPath(), QPainterPath()
    block.addRoundedRect(QRectF(5.5, 4.5, 11, 13), 1.5, 1.5)
    rail.addRoundedRect(QRectF(1, 9.6, 20, 2.8), 1, 1)
    p.fillPath(rail.subtracted(block), _ACCENT)
    _part(p, block)
    p.fillRect(QRectF(7.4, 9.6, 7.2, 2.8), _ACCENT)


def _pose(p):
    """The joint with one arm swung up, faded where it was."""
    _arms(p, QPointF(11, 12.5), (212, 60), faded=(-32,))


def _play(p):
    """A wheel with the triangle of Play."""
    _part(p, _cog(QPointF(9.0, 12.0), 6.2, 10))
    tri = QPainterPath()
    tri.moveTo(QPointF(12.5, 5.5))
    tri.lineTo(QPointF(21.0, 11.0))
    tri.lineTo(QPointF(12.5, 16.5))
    tri.closeSubpath()
    p.save()
    p.setBrush(QBrush(_ACCENT))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(tri)
    p.restore()


def _pause(p):
    """A wheel with the two bars of Pause."""
    _part(p, _cog(QPointF(9.0, 12.0), 6.2, 10))
    p.save()
    p.setBrush(QBrush(_ACCENT))
    p.setPen(Qt.PenStyle.NoPen)
    for x in (13.5, 18.0):
        p.drawRect(QRectF(x, 5.5, 3.0, 11.0))
    p.restore()


def _cog(centre, r, teeth, turn=0.0):
    """A gear wheel with its hole."""
    wheel = _ellipse_path(QRectF(centre.x() - r, centre.y() - r, 2 * r, 2 * r))
    tooth = QPainterPath()
    tooth.addRect(QRectF(-1.1, -r - 1.8, 2.2, 2.6))
    for n in range(teeth):
        wheel = wheel.united(QTransform().translate(centre.x(), centre.y())
                             .rotate(turn + 360.0 * n / teeth).map(tooth))
    hole = 0.35 * r
    return wheel.subtracted(_ellipse_path(QRectF(
        centre.x() - hole, centre.y() - hole, 2 * hole, 2 * hole)))


def _gear(p):
    """A big wheel driving a small one."""
    _part(p, _cog(QPointF(8.2, 13.2), 5.4, 9))
    p.save()
    p.setBrush(QBrush(_ACCENT))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(_cog(QPointF(16.6, 6.2), 3.0, 6, 15.0))
    p.restore()


_DRAWERS = {
    "mate": _mate, "hinge": _joint, "slider": _slider, "pose": _pose,
    "gear": _gear, "play": _play,
    "point": _point, "points": _point, "line": _line, "polyline": _polyline, "curve": _curve, "circle": _circle, "ellipse": _ellipse,
    "arc": _arc, "rectangle": _rect, "text": _text, "extrude": _extrude, "revolve": _revolve,
    "loft": _loft, "planarsrf": _planar, "sweep1": _sweep1, "sweep2": _sweep2,
    "plane": _plane, "plane3pt": _plane3pt, "srfpt": _srfpt,
    "box": _box, "sphere": _sphere, "cylinder": _cylinder, "torus": _torus,
    "move": _move, "copy": _copy, "rotate": _rotate, "scale": _scale,
    "mirror": _mirror, "orient": _orient, "setpt": _setpt, "booleanunion": _union,
    "booleandifference": _difference, "booleanintersection": _intersection, "booleansplit": _booleansplit,
    "join": _join, "delete": _delete, "trim": _trim, "split": _split,
    "offset": _offset, "fillet": _fillet, "chamfer": _chamfer,
    "explode": _explode,
    "pointson": _points,
    "undoview": _undoview, "redoview": _redoview,
    "zoomextents": _zoomextents, "zoomselected": _zoomselected,
    "hide": _hide, "isolate": _isolate, "lock": _lock,
    "lockother": _lockother,
    "mesh": _mesh, "vector": _vector, "distance": _distance, "dim": _dim,
    "dimdiameter": _dimdiameter, "dimangle": _dimangle,
    "wyrm": _wyrm, "listitem": _list_item,
    "listremove": _list_remove, "merge": _merge, "weave": _weave,
    "toggle": _toggle, "pipeline": _pipeline,
    "panel": _panel, "delaunay": _delaunay, "addition": _addition,
    "subtraction": _subtraction, "multiplication": _multiplication,
    "division": _division, "series": _series, "range": _range,
    "random": _random, "unitx": _unit_drawer("x"),
    "unity": _unit_drawer("y"), "unitz": _unit_drawer("z"),
    "contour": _contour, "level": _level, "round": _round, "concatenate": _concatenate,
    "texttag": _text_tag, "deconstructpoint": _deconstruct_point,
    "pointoncurve": _point_on_curve, "dividecurve": _divide_curve,
    "corners": _curve_corners, "meshedges": _mesh_edges,
    "group": _group, "ungroup": _ungroup,
    "custompreview": _custom_preview,
    "draftangle": _draftangle, "draftanalysis": _draftanalysis,
    "leadangle": _leadangle, "tiltangle": _tiltangle,
    "path": _path, "toolangle": _toolangle, "tool": _tool,
    "simulate": _simulate,
    "detailmove": _detailmove, "scalebar": _scalebar,
    "northarrow": _northarrow,
    "savelayout": _savelayout, "loadlayout": _loadlayout,
}


def _bars(p, rects):
    p.save()
    p.setBrush(_FILL)
    for rect in rects:
        p.drawRoundedRect(QRectF(*rect), 1.5, 1.5)
    p.restore()


def _align_drawer(how):
    """Bars lined up on the accent line, drawn over them; or three bars
    spaced evenly, the equal gaps between them tinted."""
    across = how in ("left", "center", "right", "across")

    def turn(r):
        x, y, w, h = r
        return r if across else (y, x, h, w)

    def draw(p):
        if how in ("across", "down"):
            tint = QColor(_ACCENT)
            tint.setAlpha(140)
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint)
            for a, b in ((6, 9.25), (12.75, 16)):
                p.drawRect(QRectF(*turn((a + 0.6, 8, b - a - 1.2, 6))))
            p.restore()
            _bars(p, [turn((2.5, 6, 3.5, 10)), turn((9.25, 4, 3.5, 14)),
                      turn((16, 6, 3.5, 10))])
            return
        long, short = 13, 8
        if across:
            start = {"left": lambda w: 4, "center": lambda w: 11 - w / 2,
                     "right": lambda w: 18 - w}[how]
            _bars(p, [(start(long), 5, long, 4.5),
                      (start(short), 12.5, short, 4.5)])
            x = {"left": 4, "center": 11, "right": 18}[how]
            line = (QPointF(x, 2.5), QPointF(x, 19.5))
        else:
            start = {"top": lambda h: 4, "middle": lambda h: 11 - h / 2,
                     "bottom": lambda h: 18 - h}[how]
            _bars(p, [(5, start(long), 4.5, long),
                      (12.5, start(short), 4.5, short)])
            y = {"top": 4, "middle": 11, "bottom": 18}[how]
            line = (QPointF(2.5, y), QPointF(19.5, y))
        p.save()
        p.setPen(QPen(_ACCENT, 1.7, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap))
        p.drawLine(*line)
        p.restore()
    return draw


def align_icon(how: str) -> QIcon:
    """The mark of a button that aligns, or spaces evenly, what is chosen."""
    return QIcon(_Drawn(_align_drawer(how), SIZE, 1.4))


# A text alignment button's mark, chosen and not: no gold, which reads as
# chosen on every button that has it
_TEXT_ON = QColor("#f4f4f5")
_TEXT_OFF = QColor("#8d8f95")


def _text_align_drawer(how):
    """Lines of text set left, centred or right; or a block of them
    standing on, hung from or centred on its anchor, a dot on a line
    drawn stronger than the text."""

    def draw(p, ink):
        pen = p.pen()
        pen.setColor(ink)
        p.setPen(pen)
        if how in ("left", "center", "right"):
            x_of = {"left": lambda w: 4, "center": lambda w: 11 - w / 2,
                    "right": lambda w: 18 - w}[how]
            for i, width in enumerate((14, 9, 14, 9)):
                y = 5 + i * 4
                x = x_of(width)
                p.drawLine(QPointF(x, y), QPointF(x + width, y))
            return
        anchor = {"top": 4.5, "middle": 11, "bottom": 17.5}[how]
        rows = {"top": (8, 11.5, 15), "middle": (6, 16),
                "bottom": (7, 10.5, 14)}[how]
        faint = QColor(ink)
        faint.setAlphaF(0.75)
        pen.setColor(faint)
        pen.setWidthF(1.3)
        p.setPen(pen)
        for y, width in zip(rows, (14, 9, 12) if len(rows) == 3 else (14, 10)):
            p.drawLine(QPointF(5, y), QPointF(5 + width, y))
        pen.setColor(ink)
        pen.setWidthF(1.8)
        p.setPen(pen)
        p.drawLine(QPointF(2.5, anchor), QPointF(19.5, anchor))
        _dot(p, 4, anchor, r=2.2, color=ink)

    return draw


class _Chosen(_Drawn):
    """An icon drawn brighter when its button is pressed."""

    def paint(self, painter, rect, mode, state):
        ink = _TEXT_ON if state == QIcon.State.On else _TEXT_OFF
        drawer = self.drawer
        self.drawer = lambda p: drawer(p, ink)
        try:
            super().paint(painter, rect, mode, state)
        finally:
            self.drawer = drawer

    def clone(self):
        return _Chosen(self.drawer, self.box, self.width)


def _level_choice_drawer(what: str):
    """A level mark's type or symbol, drawn in `ink`."""

    def triangle(p, ink, fill):
        tip, left, right = QPointF(11, 16), QPointF(6, 8), QPointF(16, 8)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(ink))
        if fill == "filled":
            p.drawPolygon([tip, left, right])
        elif fill == "half":
            p.drawPolygon([tip, QPointF(11, 8), right])
        p.restore()
        p.drawPolygon([tip, left, right])
        p.drawLine(QPointF(6, 8), QPointF(20, 8))

    def circle(p, ink, quarters):
        box = QRectF(5, 5, 12, 12)
        if quarters:
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(ink))
            for start in (90, 270):
                p.drawPie(box, start * 16, 90 * 16)
            p.restore()
        p.drawEllipse(box)
        p.drawLine(QPointF(2.5, 11), QPointF(19.5, 11))
        p.drawLine(QPointF(11, 2.5), QPointF(11, 19.5))

    def draw(p, ink):
        pen = QPen(p.pen())
        pen.setColor(ink)
        pen.setWidthF(1.4)
        p.setPen(pen)
        if what in ("plan", "quarters"):
            circle(p, ink, True)
        elif what == "cross":
            circle(p, ink, False)
        elif what == "side":
            triangle(p, ink, "half")
        elif what == "pick":
            p.drawEllipse(QPointF(11, 11), 5.5, 5.5)
            for a, b in (((11, 2), (11, 7)), ((11, 15), (11, 20)),
                         ((2, 11), (7, 11)), ((15, 11), (20, 11))):
                p.drawLine(QPointF(*a), QPointF(*b))
            _dot(p, 11, 11, r=1.4, color=ink)
        else:
            triangle(p, ink, what)

    return draw


def level_choice_icon(what: str) -> QIcon:
    """A button's mark for a level mark: its type ("plan", "side"), its
    symbol ("quarters", "cross", "half", "filled", "open"), or "pick"."""
    return QIcon(_Chosen(_level_choice_drawer(what), SIZE, 1.4))


def dim_arrow_icon(what: str) -> QIcon:
    """A button's mark for how a dimension's line ends: "tick" or
    "arrow"."""
    def draw(p, ink):
        pen = QPen(p.pen())
        pen.setColor(ink)
        pen.setWidthF(1.4)
        p.setPen(pen)
        p.drawLine(QPointF(17, 4), QPointF(17, 18))
        if what == "tick":
            p.drawLine(QPointF(2, 11), QPointF(20, 11))
            p.drawLine(QPointF(14, 14.5), QPointF(20, 7.5))
        else:
            p.drawLine(QPointF(2, 11), QPointF(10, 11))
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(ink))
            p.drawPolygon([QPointF(17, 11), QPointF(9.5, 8),
                           QPointF(9.5, 14)])
            p.restore()
    return QIcon(_Chosen(draw, SIZE, 1.4))


def text_align_icon(how: str) -> QIcon:
    """The mark of a button that sets how text is aligned: "left",
    "center" or "right" across, "top", "middle" or "bottom" on its
    anchor."""
    return QIcon(_Chosen(_text_align_drawer(how), SIZE, 1.6))


def wyrm_icon() -> QIcon:
    return command_icon("wyrm")


def command_icon(name: str, size: int = SIZE) -> QIcon | None:
    drawer = _DRAWERS.get(name)
    if drawer is None:
        return None
    return QIcon(_Drawn(drawer, SIZE, 1.7))


def sliders_icon() -> QIcon:
    """The Properties panel's mark, values on rails, drawn to any size."""
    return QIcon(_Drawn(_sliders, _MARK, 1.25))


# -- panel marks ------------------------------------------------------------
# Smaller than the toolbar's: they sit in a dock's title and in its tabs, so
# each drawer paints into a 16x16 logical box with a finer pen.

_MARK = 16


def _mark_pixmap(drawer) -> QPixmap:
    pix = QPixmap(_MARK * _SCALE, _MARK * _SCALE)
    pix.setDevicePixelRatio(_SCALE)
    pix.fill(Qt.GlobalColor.transparent)
    p = _painter(pix)
    pen = p.pen()
    pen.setWidthF(1.25)
    p.setPen(pen)
    drawer(p)
    p.end()
    return pix


def _sliders(p):
    """Properties: values set along rails."""
    for y, knob in ((4, 10.5), (8, 5), (12, 9)):
        p.drawLine(QPointF(2, y), QPointF(14, y))
        p.save()
        p.setBrush(QBrush(QColor("#2e2f34")))
        p.drawEllipse(QPointF(knob, y), 1.9, 1.9)
        p.restore()


def _sheets(p, fill: QColor, edge: QColor | None = None):
    """Layers: a sheet with two more under it. `edge` outlines the top
    sheet too; at tab size a fill alone is a handful of pixels inside a
    grey outline, and the colour does not read."""
    for y in (11, 8):
        p.drawPolyline([QPointF(2, y), QPointF(8, y + 3), QPointF(14, y)])
    top = QPainterPath(QPointF(8, 1.5))
    for x, y in ((14, 4.8), (8, 8.1), (2, 4.8)):
        top.lineTo(x, y)
    top.closeSubpath()
    p.save()
    if edge is not None:
        pen = p.pen()
        pen.setColor(edge)
        p.setPen(pen)
    p.setBrush(QBrush(fill))
    p.drawPath(top)
    p.restore()


def _pointer(p):
    """The selection: what was clicked, in the selection's gold."""
    arrow = QPainterPath(QPointF(4, 1.5))
    for x, y in ((4, 13), (7, 10.2), (9.2, 14.6), (11, 13.8), (8.8, 9.4),
                 (12.6, 9.4)):
        arrow.lineTo(x, y)
    arrow.closeSubpath()
    p.save()
    p.setPen(QPen(QColor(28, 24, 12), 1.0))
    p.setBrush(QBrush(QColor.fromRgbF(1.0, 0.78, 0.25)))
    p.drawPath(arrow)
    p.restore()


def _page(p):
    """Sheets: one page standing up, its corner folded, and the lines of
    its title block along the foot."""
    path = QPainterPath()
    path.moveTo(3.5, 1.5)
    path.lineTo(9.5, 1.5)
    path.lineTo(12.5, 4.5)
    path.lineTo(12.5, 14.5)
    path.lineTo(3.5, 14.5)
    path.closeSubpath()
    p.save()
    p.setBrush(QBrush(_FILL))
    p.drawPath(path)
    p.restore()
    p.drawLine(QPointF(9.5, 1.5), QPointF(9.5, 4.5))
    p.drawLine(QPointF(9.5, 4.5), QPointF(12.5, 4.5))
    p.drawLine(QPointF(5.5, 11.5), QPointF(10.5, 11.5))


def _tree(p):
    """Structure: a box with two more hung under it."""
    p.save()
    p.setBrush(QBrush(_FILL))
    p.drawRect(QRectF(2.5, 1.5, 6, 4))
    for y in (6.5, 11):
        p.drawRect(QRectF(8.5, y, 6, 3.5))
    p.restore()
    p.drawPolyline([QPointF(5.5, 5.5), QPointF(5.5, 12.75),
                    QPointF(8.5, 12.75)])
    p.drawLine(QPointF(5.5, 8.25), QPointF(8.5, 8.25))


def sheet_mark() -> QIcon:
    """A sheet's tab mark in Properties: the Sheets list's own glyph."""
    return QIcon(_mark_pixmap(_page))


def _view_frame(p):
    p.drawRoundedRect(QRectF(1.5, 3.5, 13, 9), 1.5, 1.5)
    p.drawEllipse(QPointF(8, 8), 2.4, 2.4)


def view_mark() -> QIcon:
    """The model pane's mark in Properties, shown with nothing picked."""
    return QIcon(_mark_pixmap(_view_frame))


def panel_icon(name: str) -> QPixmap:
    """The mark at the left of a panel's title: "properties", "layers",
    "sheets", "structure" or "joints"."""
    if name == "joints":
        return _mark_pixmap(_small(_joint))
    if name == "structure":
        return _mark_pixmap(_tree)
    if name == "sheets":
        return _mark_pixmap(_page)
    if name == "layers":
        return _mark_pixmap(lambda p: _sheets(p, _FILL))
    return _mark_pixmap(_sliders)


def layer_mark(rgb) -> QIcon:
    """A layer's tab mark: the Layers panel's own glyph, its top sheet in
    the layer's colour, so the tab says both what it is and which."""
    color = QColor.fromRgbF(*rgb)
    return QIcon(_mark_pixmap(lambda p: _sheets(p, color, color)))


def selection_mark() -> QIcon:
    return QIcon(_mark_pixmap(_pointer))


# -- layer switches -------------------------------------------------------
# What the Layers list draws instead of check boxes. A switch that is in its
# usual state (shown, unlocked) is drawn quietly and the unusual one stands
# out, so a glance down the column finds the hidden and the locked layers.

_SWITCH_INK = {"on": QColor("#b8b9bd"), "off": QColor(150, 151, 156, 110),
               "superposed": QColor("#8fb8de"),
               "locked": QColor("#e8e9ea"), "inherited": QColor("#7a7b80")}
_switches: dict = {}


def _eye(p, open_: bool):
    almond = QPainterPath(QPointF(2, 8))
    almond.quadTo(QPointF(8, 0.3), QPointF(14, 8))
    almond.quadTo(QPointF(8, 15.7), QPointF(2, 8))
    p.drawPath(almond)
    p.save()
    p.setBrush(QBrush(p.pen().color()))
    p.drawEllipse(QPointF(8, 8), 2.0, 2.0)
    p.restore()
    if not open_:
        p.drawLine(QPointF(3, 13.5), QPointF(13, 2.5))


def _ghost_eye(p):
    """A superposed layer: the eye's outline dashed, nothing in it to see,
    and a cross where the pupil was, for the snaps it still offers."""
    pen = p.pen()
    p.save()
    dashed = QPen(pen)
    dashed.setDashPattern([2.0, 1.6])
    p.setPen(dashed)
    almond = QPainterPath(QPointF(2, 8))
    almond.quadTo(QPointF(8, 0.3), QPointF(14, 8))
    almond.quadTo(QPointF(8, 15.7), QPointF(2, 8))
    p.drawPath(almond)
    p.restore()
    p.drawLine(QPointF(8, 5.5), QPointF(8, 10.5))
    p.drawLine(QPointF(5.5, 8), QPointF(10.5, 8))


def _padlock(p, shut: bool):
    (_lock_shut if shut else _lock_open)(p)


def _inked(drawer, ink: QColor):
    """The drawer in `ink`, its strokes laid down opaque and the ink's
    transparency put on the whole glyph after, so where strokes cross a
    faint glyph does not come out darker."""
    def draw(p):
        pen = p.pen()
        pen.setColor(QColor(ink.red(), ink.green(), ink.blue()))
        p.setPen(pen)
        drawer(p)
        if ink.alpha() < 255:
            p.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_DestinationIn)
            p.fillRect(QRectF(0, 0, _MARK, _MARK),
                       QColor(0, 0, 0, ink.alpha()))
    return draw


def switch_glyph(kind: str, state: str) -> QPixmap:
    """The glyph for a layer switch: `kind` "visible" or "locked", and
    `state` "on" or "off", "inherited" for a lock that is closed by a
    parent rather than by the layer itself, or "superposed" for a layer
    hidden but snapped to."""
    key = (kind, state)
    if key not in _switches:
        if kind == "visible" and state == "superposed":
            ink = _SWITCH_INK["superposed"]
            drawer = _ghost_eye
        elif kind == "visible":
            ink = _SWITCH_INK["on" if state == "on" else "off"]
            drawer = lambda p: _eye(p, state == "on")  # noqa: E731
        else:
            ink = _SWITCH_INK["locked" if state == "on" else state]
            drawer = lambda p: _padlock(p, state != "off")  # noqa: E731

        inked = _inked(drawer, ink)
        _switches[key] = _mark_pixmap(inked)
    return _switches[key]


def _crosshair(p):
    p.drawEllipse(QPointF(8, 8), 3.5, 3.5)
    for a, b in (((8, 1.5), (8, 4.5)), ((8, 11.5), (8, 14.5)),
                 ((1.5, 8), (4.5, 8)), ((11.5, 8), (14.5, 8))):
        p.drawLine(QPointF(*a), QPointF(*b))


def _folder(p):
    path = QPainterPath(QPointF(2, 4))
    path.lineTo(6, 4)
    path.lineTo(7.5, 5.5)
    path.lineTo(14, 5.5)
    path.lineTo(14, 13)
    path.lineTo(2, 13)
    path.closeSubpath()
    p.drawPath(path)


def _half_disc(p):
    p.drawEllipse(QPointF(8, 8), 5.5, 5.5)
    half = QPainterPath(QPointF(8, 2.5))
    half.arcTo(QRectF(2.5, 2.5, 11, 11), 90, 180)
    half.closeSubpath()
    p.save()
    p.setBrush(QBrush(p.pen().color()))
    p.drawPath(half)
    p.restore()


def _plus(p):
    p.drawLine(QPointF(8, 3), QPointF(8, 13))
    p.drawLine(QPointF(3, 8), QPointF(13, 8))


def _arrow(p):
    p.drawLine(QPointF(3, 8), QPointF(13, 8))
    p.drawLine(QPointF(9.5, 4.5), QPointF(13, 8))
    p.drawLine(QPointF(9.5, 11.5), QPointF(13, 8))


def _lock_shut(p):
    p.drawRoundedRect(QRectF(4, 7.5, 8, 6.5), 1.3, 1.3)
    shackle = QPainterPath(QPointF(5.6, 7.5))
    shackle.lineTo(5.6, 5.2)
    shackle.arcTo(QRectF(5.6, 2.8, 4.8, 4.8), 180, -180)
    shackle.lineTo(10.4, 7.5)
    p.drawPath(shackle)


def _lock_open(p):
    """The shackle swung out to the right, its free leg well clear of the
    body, so open reads as open and not as a faint closed lock."""
    p.drawRoundedRect(QRectF(1.5, 7.5, 8, 6.5), 1.3, 1.3)
    shackle = QPainterPath(QPointF(7.9, 7.5))
    shackle.lineTo(7.9, 4.6)
    shackle.arcTo(QRectF(7.9, 2.2, 4.8, 4.8), 180, -180)
    shackle.lineTo(12.7, 6.2)
    p.drawPath(shackle)


def _cross(p):
    p.drawLine(QPointF(4, 4), QPointF(12, 12))
    p.drawLine(QPointF(12, 4), QPointF(4, 12))


_VIEW_GLYPHS = {"target": _crosshair, "folder": _folder, "gray": _half_disc,
                "add": _plus, "remove": _cross, "arrow": _arrow,
                "locked": _lock_shut, "unlocked": _lock_open}


def view_glyph(name: str, on: bool = True) -> QPixmap:
    """A small glyph for the view page's buttons, inked like a layer
    switch: bright when on, faint when off."""
    key = ("view", name, on)
    if key not in _switches:
        ink = _SWITCH_INK["on" if on else "off"]
        drawer = _VIEW_GLYPHS[name]

        inked = _inked(drawer, ink)
        _switches[key] = _mark_pixmap(inked)
    return _switches[key]


# -- list buttons -----------------------------------------------------------
# The row under the Layers and Sheets lists: one pen, one box, and the part
# of a glyph that makes something new in the accent gold.

def _accent_plus(p, cx, cy, arm):
    p.save()
    pen = p.pen()
    pen.setColor(_ACCENT)
    p.setPen(pen)
    p.drawLine(QPointF(cx, cy - arm), QPointF(cx, cy + arm))
    p.drawLine(QPointF(cx - arm, cy), QPointF(cx + arm, cy))
    p.restore()


def _btn_new(p):
    _accent_plus(p, 8, 8, 4.5)


def _btn_sublayer(p):
    """The Layers mark two sheets deep, and a new one."""
    p.save()
    p.scale(0.72, 0.72)
    p.drawPolyline([QPointF(2, 8.5), QPointF(8, 11.5), QPointF(14, 8.5)])
    top = QPainterPath(QPointF(8, 2.5))
    for x, y in ((14, 5.8), (8, 9.1), (2, 5.8)):
        top.lineTo(x, y)
    top.closeSubpath()
    p.setBrush(QBrush(_FILL))
    p.drawPath(top)
    p.restore()
    _accent_plus(p, 12, 12, 3)


def _btn_group(p):
    _folder(p)
    _accent_plus(p, 8, 9.3, 2.2)


def _btn_out(p):
    p.drawPolyline([QPointF(12, 13.5), QPointF(12, 6), QPointF(4, 6)])
    p.drawPolyline([QPointF(6.8, 3.2), QPointF(4, 6), QPointF(6.8, 8.8)])


def _btn_up(p):
    p.drawLine(QPointF(8, 13.5), QPointF(8, 2.5))
    p.drawPolyline([QPointF(4.5, 6), QPointF(8, 2.5), QPointF(11.5, 6)])


def _btn_down(p):
    p.drawLine(QPointF(8, 2.5), QPointF(8, 13.5))
    p.drawPolyline([QPointF(4.5, 10), QPointF(8, 13.5), QPointF(11.5, 10)])


def _btn_delete(p):
    p.drawLine(QPointF(2.5, 4.5), QPointF(13.5, 4.5))
    p.drawPolyline([QPointF(6.3, 4.5), QPointF(6.3, 2.3), QPointF(9.7, 2.3),
                    QPointF(9.7, 4.5)])
    p.drawPolyline([QPointF(4, 4.5), QPointF(4.9, 14), QPointF(11.1, 14),
                    QPointF(12, 4.5)])
    p.drawLine(QPointF(6.9, 7), QPointF(6.9, 11.5))
    p.drawLine(QPointF(9.1, 7), QPointF(9.1, 11.5))


def _btn_remove(p):
    p.drawLine(QPointF(3.5, 8), QPointF(12.5, 8))


def _btn_home(p):
    p.drawPolyline([QPointF(2.5, 8), QPointF(8, 2.8), QPointF(13.5, 8)])
    p.drawPolyline([QPointF(4.2, 6.6), QPointF(4.2, 13.2),
                    QPointF(11.8, 13.2), QPointF(11.8, 6.6)])


def _btn_limits(p):
    """A way between two ends."""
    for x in (2.5, 13.5):
        p.drawLine(QPointF(x, 4), QPointF(x, 12))
    p.drawLine(QPointF(5, 8), QPointF(11, 8))
    p.drawPolyline([QPointF(6.8, 6), QPointF(4.8, 8), QPointF(6.8, 10)])
    p.drawPolyline([QPointF(9.2, 6), QPointF(11.2, 8), QPointF(9.2, 10)])


def _small(drawer):
    """A tool's drawer fitted to the 16x16 mark box, its pen as it was."""
    def draw(p):
        k = _MARK / SIZE
        pen = p.pen()
        pen.setWidthF(pen.widthF() / k)
        p.scale(k, k)
        p.setPen(pen)
        drawer(p)
    return draw


def joint_mark(kind: str) -> QPixmap:
    """The mark of a joint's row: "Hinge" or "Slider"."""
    return _mark_pixmap(_small(_slider if kind == "Slider" else _joint))


_LIST_GLYPHS = {"new": _btn_new, "sublayer": _btn_sublayer,
                "group": _btn_group, "out": _btn_out, "up": _btn_up,
                "down": _btn_down, "delete": _btn_delete,
                "remove": _btn_remove, "home": _btn_home,
                "limits": _btn_limits, "hinge": _small(_joint),
                "slider": _small(_slider), "pose": _small(_pose),
                "gear": _small(_gear), "play": _small(_play),
                "pause": _small(_pause)}


def list_icon(name: str) -> QIcon:
    """A button glyph for the row under the Layers and Sheets lists."""
    return QIcon(_Drawn(_LIST_GLYPHS[name], _MARK, 1.3))


# -- structure rows ---------------------------------------------------------
# What a row of the Structure panel holds, drawn in the 16x16 mark box.

def _kind_point(p):
    for a, b in ((2, 5), (11, 14)):
        p.drawLine(QPointF(a, 8), QPointF(b, 8))
        p.drawLine(QPointF(8, a), QPointF(8, b))
    _dot(p, 8, 8, r=2)


def _kind_curve(p):
    path = QPainterPath(QPointF(2.5, 13))
    path.cubicTo(8, 15, 6, 2, 13.5, 3)
    p.drawPath(path)
    _dot(p, 2.5, 13, r=1.3)
    _dot(p, 13.5, 3, r=1.3)


def _kind_surface(p):
    path = QPainterPath(QPointF(2, 12))
    path.cubicTo(5, 10, 7, 13, 10, 12)
    path.lineTo(14, 5)
    path.cubicTo(11, 6, 9, 3, 6, 5)
    path.closeSubpath()
    p.fillPath(path, _FILL)
    p.drawPath(path)


def _cube(p, ink=None):
    if ink is not None:
        pen = QPen(p.pen())
        pen.setColor(ink)
        p.setPen(pen)
    outline = QPainterPath(QPointF(2.5, 5.5))
    for c in ((5.5, 2.5), (13.5, 2.5), (13.5, 10.5), (10.5, 13.5),
              (2.5, 13.5)):
        outline.lineTo(*c)
    outline.closeSubpath()
    p.fillPath(outline, _FILL)
    p.drawPath(outline)
    p.drawLine(QPointF(2.5, 5.5), QPointF(10.5, 5.5))
    p.drawLine(QPointF(10.5, 5.5), QPointF(13.5, 2.5))
    p.drawLine(QPointF(10.5, 5.5), QPointF(10.5, 13.5))


def _kind_solid(p):
    _cube(p)


def _kind_block(p):
    _cube(p, _ACCENT)


def _kind_mesh(p):
    rim = [QPointF(8, 2), QPointF(13.2, 5), QPointF(13.2, 11),
           QPointF(8, 14), QPointF(2.8, 11), QPointF(2.8, 5)]
    p.fillPath(_ring_path(rim), _FILL)
    p.drawPath(_ring_path(rim))
    for corner in rim:
        p.drawLine(QPointF(8, 8.5), corner)


def _ring_path(points):
    path = QPainterPath(points[0])
    for c in points[1:]:
        path.lineTo(c)
    path.closeSubpath()
    return path


def _kind_pointcloud(p):
    for x, y in ((3, 11), (5.5, 5), (8, 9), (11, 4), (12.5, 11.5),
                 (7.5, 13.5), (10, 7.5), (3.5, 7.5)):
        _dot(p, x, y, r=1.1, color=_STROKE)


def _kind_group(p):
    back, front = QPainterPath(), QPainterPath()
    back.addRoundedRect(QRectF(2.5, 2.5, 8, 8), 1.5, 1.5)
    front.addRoundedRect(QRectF(5.5, 5.5, 8, 8), 1.5, 1.5)
    p.drawPath(back.subtracted(front))
    p.fillPath(front, _FILL)
    p.drawPath(front)


def _kind_picture(p):
    p.fillRect(QRectF(2.5, 3.5, 11, 9), _FILL)
    p.drawRect(QRectF(2.5, 3.5, 11, 9))
    p.drawPolyline(QPolygonF([QPointF(2.5, 12), QPointF(6.5, 7.5),
                              QPointF(9, 10), QPointF(10.5, 8.5),
                              QPointF(13.5, 11.5)]))
    _dot(p, 10.5, 6, r=1.1)


def _kind_hatch(p):
    p.drawRect(QRectF(2.5, 2.5, 11, 11))
    p.save()
    p.setClipRect(QRectF(2.5, 2.5, 11, 11))
    p.setPen(QPen(_FADED, 1))
    for x in range(-8, 16, 4):
        p.drawLine(QPointF(x, 14), QPointF(x + 12, 2))
    p.restore()


_KIND_GLYPHS = {
    "point": _kind_point, "curve": _kind_curve, "surface": _kind_surface,
    "solid": _kind_solid, "mesh": _kind_mesh,
    "pointcloud": _kind_pointcloud, "block": _kind_block,
    "group": _kind_group, "picture": _kind_picture, "hatch": _kind_hatch,
    "compound": _kind_group,
}


@functools.cache
def kind_icon(kind: str) -> QIcon:
    """A Structure row's mark: what an object is ("point", "curve",
    "surface", "solid", "mesh", "pointcloud", ...), or "block" or
    "group" for a row that holds others."""
    return QIcon(_Drawn(_KIND_GLYPHS.get(kind, _kind_group), _MARK, 1.25))


def swatch(rgb) -> QIcon:
    """A small rounded square of colour, for a drop-down entry that is a
    colour: the Ink and Layer colour of a hatch, or one picked for it."""
    def draw(p):
        p.setPen(QPen(QColor(0, 0, 0, 110), 1))
        p.setBrush(QColor.fromRgbF(*rgb[:3]))
        p.drawRoundedRect(QRectF(2.5, 2.5, 11, 11), 2.5, 2.5)
    return QIcon(_mark_pixmap(draw))


_MOUSE_PX = 16


@functools.cache
def mouse_button_img(side: str) -> str:
    """An <img> of a mouse with its left or right button lit, for a tooltip
    to say which click does what. Embedded, so no file has to be found."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    pix = QPixmap(_MOUSE_PX * 4, _MOUSE_PX * 4)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.scale(4, 4)
    _ready(p, 1.1)
    body = QPainterPath()
    body.addRoundedRect(QRectF(3, 1, 10, 14), 5, 5)
    half = QPainterPath()
    half.addRect(QRectF(3, 1, 5, 6) if side == "left" else QRectF(8, 1, 5, 6))
    p.fillPath(body.intersected(half), _ACCENT)
    p.drawPath(body)
    p.drawLine(QPointF(3, 7), QPointF(13, 7))
    p.drawLine(QPointF(8, 1), QPointF(8, 7))
    p.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    uri = "data:image/png;base64," + bytes(data.toBase64()).decode()
    return (f'<img src="{uri}" width="{_MOUSE_PX}" height="{_MOUSE_PX}" '
            f'style="vertical-align: middle">')
