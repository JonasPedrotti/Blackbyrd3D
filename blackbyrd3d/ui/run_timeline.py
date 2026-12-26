"""The bar along the bottom of the viewport while a robot run plays: play
and pause, where it stands, a track to drag, the paths in gold with their
names, the moves between in grey and red ticks where something goes wrong."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPolygonF
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel,
                               QToolTip, QWidget)

from . import theme

GOLD = QColor(theme.ACCENT)
GREY = QColor("#5a5c63")
TRACK = QColor("#25272b")
RED = QColor.fromRgbF(*theme.CLASH_COLOR)
HEAD = QColor("#e8e8ea")
INK = QColor("#202226")
MARGIN = 10
BELOW = 34                  # clear of the space tabs at the bottom left
WIDEST = 980
GRAB = 5                    # pixels either side a red tick is caught


class _Track(QWidget):
    seek = Signal(float)

    def __init__(self, parent):
        super().__init__(parent)
        self.length = 1.0
        self.t = 0.0
        self.spans: list = []           # (start, end, name or "")
        self.marks: list = []           # (start, end, what)
        self.setMinimumHeight(24)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def x_of(self, t: float) -> float:
        return 1 + (self.width() - 2) * t / max(self.length, 1e-9)

    def t_of(self, x: float) -> float:
        f = (x - 1) / max(self.width() - 2, 1)
        return min(max(f, 0.0), 1.0) * self.length

    def mark_at(self, x: float):
        best = None
        for mark in self.marks:
            a, b = self.x_of(mark[0]), self.x_of(mark[1])
            gap = 0.0 if a <= x <= b else min(abs(x - a), abs(x - b))
            if gap <= GRAB and (best is None or gap < best[0]):
                best = (gap, mark)
        return None if best is None else best[1]

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(TRACK)
        p.drawRoundedRect(QRectF(self.rect()), 4, 4)
        metrics = QFontMetrics(self.font())
        for a, b, name in self.spans:
            x0, x1 = self.x_of(a), self.x_of(b)
            if name:
                box = QRectF(x0, 3, max(x1 - x0, 2), h - 6)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(GOLD)
                p.drawRoundedRect(box, 3, 3)
                text = metrics.elidedText(name, Qt.TextElideMode.ElideRight,
                                          int(box.width()) - 6)
                if len(text) > 1:
                    p.setPen(INK)
                    p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(GREY)
                p.drawRect(QRectF(x0, h / 2 - 1.5, max(x1 - x0, 1), 3))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(RED)
        for a, b, _what in self.marks:
            x0, x1 = self.x_of(a), self.x_of(b)
            p.drawRect(QRectF(min(x0, x1 - 1) - 1, 0, max(x1 - x0, 1) + 2,
                              h))
        x = self.x_of(self.t)
        p.setBrush(HEAD)
        p.drawRect(QRectF(x - 1, 0, 2, h))
        p.drawPolygon(QPolygonF([QPointF(x - 5, 0), QPointF(x + 5, 0),
                                 QPointF(x, 5)]))
        p.end()

    def mousePressEvent(self, ev):
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        x = ev.position().x()
        mark = self.mark_at(x)
        self.seek.emit(mark[0] if mark is not None else self.t_of(x))

    def mouseMoveEvent(self, ev):
        x = ev.position().x()
        if ev.buttons() & Qt.MouseButton.LeftButton:
            self.seek.emit(self.t_of(x))
            return
        mark = self.mark_at(x)
        tip = mark[2] if mark is not None else ""
        if not tip:
            t = self.t_of(x)
            tip = next((name for a, b, name in self.spans
                        if name and a <= t <= b), "")
        if tip:
            QToolTip.showText(ev.globalPosition().toPoint(), tip, self)
        else:
            QToolTip.hideText()


class _PlayButton(QAbstractButton):
    """A triangle to play, two bars to pause, drawn rather than typed:
    the glyphs sat crooked in some fonts."""

    def __init__(self, parent):
        super().__init__(parent)
        self.running = False
        self.setFixedSize(28, 26)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, ev):
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        if self.underMouse():
            p.setBrush(QColor("#3a3d43"))
            p.drawRoundedRect(QRectF(self.rect()), 4, 4)
        cx, cy = self.width() / 2, self.height() / 2
        p.setBrush(HEAD)
        if self.running:
            for x in (cx - 4.5, cx + 1.5):
                p.drawRoundedRect(QRectF(x, cy - 6, 3, 12), 1, 1)
        else:
            p.drawPolygon(QPolygonF([QPointF(cx - 4, cy - 6.5),
                                     QPointF(cx + 6, cy),
                                     QPointF(cx - 4, cy + 6.5)]))
        p.end()


class RunTimeline(QFrame):
    """Sits over the bottom of `vp`, as wide as it lets, and follows it
    when it is resized. `seek` gives a second to go to, `toggle` asks to
    play or pause."""

    seek = Signal(float)
    toggle = Signal()

    def __init__(self, vp):
        super().__init__(vp)
        self.vp = vp
        self.setObjectName("runTimeline")
        self.setStyleSheet(
            "#runTimeline { background: #2b2d31; border: 1px solid #45484f;"
            " border-radius: 6px; }"
            "QLabel { color: #c4c5c9; background: transparent; }")
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 5, 10, 5)
        row.setSpacing(8)
        self.button = _PlayButton(self)
        self.button.clicked.connect(self.toggle.emit)
        self.track = _Track(self)
        self.track.seek.connect(self.seek.emit)
        self.clock = QLabel(self)
        self.clock.setMinimumWidth(QFontMetrics(self.clock.font())
                                   .horizontalAdvance(
                                       "000.0 / 000.0 s   checking 100%"))
        row.addWidget(self.button)
        row.addWidget(self.track, 1)
        row.addWidget(self.clock)
        self.checking = ""
        self.set_time(0.0, False)
        vp.installEventFilter(self)
        self.place()
        self.show()
        self.raise_()

    def set_run(self, length: float, spans: list):
        self.track.length = max(length, 1e-9)
        self.track.spans = list(spans)
        self.track.update()

    def set_marks(self, marks: list, checking: str = ""):
        self.track.marks = list(marks)
        self.checking = checking
        self.track.update()
        self._say()

    def set_time(self, t: float, running: bool):
        self.track.t = t
        self.button.running = running
        self.button.update()
        self.button.setToolTip("Pause" if running else "Play")
        self.track.update()
        self._say()

    def _say(self):
        text = f"{self.track.t:.1f} / {self.track.length:.1f} s"
        if self.checking:
            text += f"   {self.checking}"
        self.clock.setText(text)

    def place(self):
        vp = self.vp
        width = min(vp.width() - 2 * MARGIN, WIDEST)
        self.resize(max(width, 200), 36)
        self.move((vp.width() - self.width()) // 2,
                  vp.height() - self.height() - BELOW)

    def eventFilter(self, obj, ev):
        if obj is self.vp and ev.type() == QEvent.Type.Resize:
            self.place()
        return False

    def close_bar(self):
        self.vp.removeEventFilter(self)
        self.hide()
        self.deleteLater()
