"""Films the real Blackbyrd3D window, one frame at a time.

A scene moves a drawn mouse pointer, types and clicks. The window gets real
input events and is grabbed after each step, so a clip runs smoothly however
slowly it was made. Needs a display; the window takes no input of its own
meanwhile, so the mouse and keyboard stay free for other work.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp(prefix="byrd_video_")
os.environ["BYRD3D_CONFIG"] = os.path.join(_TMP, "settings.json")
os.environ["BYRD3D_JOURNAL_DIR"] = os.path.join(_TMP, "journals")
os.environ["BYRD3D_AUTOSAVE_DIR"] = os.path.join(_TMP, "autosave")
os.environ["BYRD3D_NO_WELCOME"] = "1"
os.environ["BYRD3D_NO_RPC"] = "1"
os.environ["BYRD3D_NO_RECOVER"] = "1"
os.environ["QT_SCALE_FACTOR"] = str(4 / 3)       # 1440 x 810 fills 1080p

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor, QFont, QImage, QKeyEvent, QLinearGradient, QMouseEvent, QPainter,
    QPainterPath, QPen)
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

W, H, FPS = 1920, 1080, 30
GOLD, LIGHT, DARK = QColor("#e6bd67"), QColor("#e2e4e8"), QColor("#18191c")
NONE = Qt.KeyboardModifier.NoModifier


def ease(t: float) -> float:
    return t * t * (3 - 2 * t)


class Studio:
    def __init__(self, out: str):
        self.app = QApplication.instance() or QApplication(sys.argv)
        import blackbyrd3d.commands  # noqa: F401
        from blackbyrd3d.app import MainWindow
        from blackbyrd3d.media.encode import writer_for
        from blackbyrd3d.ui import theme
        self.app.setStyle("Fusion")
        self.app.setStyleSheet(theme.stylesheet())
        self.window = w = MainWindow()
        w.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
        w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        w.setGeometry(40, 40, 1440, 810)
        w.show()
        self.settle(1.0)
        w.start_new("mm")
        w.show_perspective_alone()
        self.settle(1.0)
        self.vp = w.viewport
        self.hand_on = self.vp                   # what the mouse events go to
        self.line = w.command_line.input
        self.mouse = QPointF(900, 420)           # in the window
        self.down = 0.0                          # the pointer's click ring
        self.title, self.title_alpha = "", 0.0
        self.keys, self.keys_alpha = "", 0.0
        self.caps, self.lit = (), ""             # (key, what it does)
        self.black = 0.0
        self.card, self.card_alpha = None, 0.0
        self.pace = 4                            # frames to a key
        self.turn = 0.0                          # degrees a frame
        self.frames = 0
        self.stills = os.environ.get("BYRD3D_STILLS")
        self.writer = writer_for(out, W, H, FPS)

    def _events(self):
        self.app.processEvents()
        # with no event loop running, Qt leaves these for later
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def settle(self, seconds: float):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self._events()
            time.sleep(0.005)

    # ------------------------------------------------------------ the frames
    def frame(self, n: int = 1):
        for _ in range(n):
            if self.turn:
                self.vp.camera.azimuth += math.radians(self.turn)
                self.vp.update()
            self._events()
            img = self._grabbed()
            if (img.width(), img.height()) != (W, H):
                img = img.scaled(W, H, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._draw_title(p)
            self._draw_keys(p)
            self._draw_caps(p)
            self._draw_pointer(p)
            if self.black > 0:
                c = QColor(DARK)
                c.setAlphaF(min(1.0, self.black))
                p.fillRect(img.rect(), c)
            if self.card_alpha > 0:
                p.setOpacity(self.card_alpha)
                p.drawImage(0, 0, self.card)
            p.end()
            self.put(img)
            self.down = max(0.0, self.down - 0.12)
            self.keys_alpha = max(0.0, self.keys_alpha - 0.018)

    def _grabbed(self) -> QImage:
        paper = self.vp.space != "model"
        # what is painted on a sheet would spoil the grab of the window, so
        # the sheet is held back, then laid over it under what floats there
        self.vp.paint_held = paper
        pix = self.window.grab()
        self.vp.paint_held = False
        if paper:
            p = QPainter(pix)
            corner = self.vp.mapTo(self.window, QPoint(0, 0))
            p.setClipRect(QRect(corner, self.vp.size()))
            p.drawImage(corner, self.vp.grabFramebuffer())
            tops = [c for c in self.vp.children() if isinstance(c, QWidget)]
            tops += [self.window._space_tab_row,
                     self.window.command_line.suggestions]
            for w in tops:
                if w.isVisible() and not w.isWindow():
                    p.drawPixmap(w.mapTo(self.window, QPoint(0, 0)), w.grab())
            p.end()
        img = pix.toImage()
        img.setDevicePixelRatio(1.0)
        return img

    def put(self, img: QImage):
        self.writer.write(img)
        if self.stills and self.frames % 15 == 0:
            img.scaledToWidth(960, Qt.TransformationMode.SmoothTransformation
                              ).save(os.path.join(
                                  self.stills, f"{self.frames:04d}.jpg"))
        self.frames += 1

    def wait(self, seconds: float):
        self.frame(max(1, round(seconds * FPS)))

    def _on_view(self) -> QRectF:
        at = self.vp.mapTo(self.window, self.vp.rect().topLeft())
        k = W / self.window.width()
        return QRectF(at.x() * k, at.y() * k, self.vp.width() * k,
                      self.vp.height() * k)

    def _draw_title(self, p):
        if self.title_alpha <= 0:
            return
        view = self._on_view()
        f = QFont("Segoe UI")
        f.setPixelSize(44)
        f.setWeight(QFont.Weight.DemiBold)
        self._pill(p, f, self.title, LIGHT, view.y() + 18, self.title_alpha)

    def _draw_keys(self, p):
        if self.keys_alpha <= 0 or not self.keys:
            return
        view = self._on_view()
        f = QFont("Consolas")
        f.setPixelSize(40)
        self._pill(p, f, self.keys, GOLD, view.bottom() - 130,
                   self.keys_alpha)

    def _draw_caps(self, p):
        """A row of keys with what each does under it, the pressed one lit."""
        view, side, pitch = self._on_view(), 78, 156
        x = view.center().x() - (len(self.caps) - 1) * pitch / 2
        base = view.bottom() - 206
        cap, says = QFont("Segoe UI"), QFont("Segoe UI")
        cap.setPixelSize(30)
        cap.setWeight(QFont.Weight.DemiBold)
        says.setPixelSize(20)
        for key, what in self.caps:
            lit = key == self.lit
            body = QRectF(x - side / 2, base, side, side + 8)
            top = QRectF(x - side / 2 + 7, base + (8 if lit else 3),
                         side - 14, side - 14)
            p.setPen(QPen(QColor("#0d0e10"), 2))
            p.setBrush(QColor("#a8853f") if lit else QColor("#232428"))
            p.drawRoundedRect(body, 13, 13)
            p.setPen(QPen(QColor("#f3d28a") if lit else QColor("#55565d"),
                          1.5))
            p.setBrush(GOLD if lit else QColor("#3a3b41"))
            p.drawRoundedRect(top, 9, 9)
            p.setPen(DARK if lit else LIGHT)
            p.setFont(cap)
            p.drawText(top, Qt.AlignmentFlag.AlignCenter, key)
            p.setFont(says)
            wide = p.fontMetrics().horizontalAdvance(what) + 20
            plate = QRectF(x - wide / 2, base + side + 16, wide, 30)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(27, 28, 31, 225))
            p.drawRoundedRect(plate, 7, 7)
            p.setPen(GOLD if lit else LIGHT)
            p.drawText(plate, Qt.AlignmentFlag.AlignCenter, what)
            x += pitch

    def _pill(self, p, font, text, color, top, alpha):
        """Text on a dark plate, so it reads over paper as well."""
        p.setFont(font)
        wide = p.fontMetrics().horizontalAdvance(text) + 56
        box = QRectF(self._on_view().center().x() - wide / 2, top, wide, 68)
        p.setOpacity(min(1.0, alpha))
        p.setPen(QPen(QColor("#3a3b40"), 2))
        p.setBrush(QColor(27, 28, 31, 235))
        p.drawRoundedRect(box, 12, 12)
        p.setPen(color)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.setOpacity(1.0)

    def _draw_pointer(self, p):
        k = W / self.window.width()
        x, y = self.mouse.x() * k, self.mouse.y() * k
        if self.down > 0:
            c = QColor(GOLD)
            c.setAlphaF(self.down)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(c, 4))
            r = 12 + 26 * (1 - self.down)
            p.drawEllipse(QPointF(x, y), r, r)
        if (self.hand_on is self.vp
                and getattr(self.vp, "_cursor_shape", None) == "drawn"):
            return                      # the view draws its own cross
        arrow = QPainterPath(QPointF(x, y))
        for dx, dy in ((0, 34), (8, 26.5), (13.5, 39), (19.5, 36.5),
                       (14, 24), (25, 24)):
            arrow.lineTo(x + dx, y + dy)
        arrow.closeSubpath()
        p.setPen(QPen(QColor(20, 20, 22), 2.5))
        p.setBrush(QColor("white"))
        p.drawPath(arrow)

    # ------------------------------------------------------------- the mouse
    def _send(self, kind, button, buttons, mods=NONE):
        to = self.hand_on
        local = QPointF(to.mapFrom(self.window, self.mouse))
        ev = QMouseEvent(kind, local, to.mapToGlobal(local), button,
                         buttons, mods)
        self.app.sendEvent(to, ev)

    def at(self, world) -> QPointF:
        """Where a point of the model stands in the window."""
        import numpy as np
        x, y, _w = self.vp.camera.project(
            np.array([world], float), self.vp.width(), self.vp.height())[0]
        return QPointF(self.vp.mapTo(self.window, QPointF(x, y)))

    def on_paper(self, x, y, about=(0, 0)) -> QPointF:
        """Where a point of the sheet stands in the window."""
        at = self.vp.layout_view.paper_to_screen(x + about[0], y + about[1])
        return QPointF(self.vp.mapTo(self.window, QPointF(*at)))

    def move(self, to, seconds: float = 0.5, button=None):
        """Glide to a point of the model (three numbers) or the window."""
        to = to if isinstance(to, QPointF) else self.at(to)
        start, n = QPointF(self.mouse), max(1, round(seconds * FPS))
        held = button or Qt.MouseButton.NoButton
        for i in range(1, n + 1):
            self.mouse = start + (to - start) * ease(i / n)
            self._send(QEvent.Type.MouseMove, Qt.MouseButton.NoButton, held)
            self.frame()

    def click(self, to=None, seconds: float = 0.5):
        if to is not None:
            self.move(to, seconds)
        left = Qt.MouseButton.LeftButton
        self.down = 1.0
        self._send(QEvent.Type.MouseButtonPress, left, left)
        self._send(QEvent.Type.MouseButtonRelease, left,
                   Qt.MouseButton.NoButton)
        self.frame(4)

    def drag(self, points, seconds: float = 1.5, reach: float = 0.5):
        """Press on the first point, go through the others, let go."""
        left = Qt.MouseButton.LeftButton
        points = [p if isinstance(p, QPointF) else self.at(p) for p in points]
        self.move(points[0], reach)
        self.frame(2)
        self.down = 1.0
        self._send(QEvent.Type.MouseButtonPress, left, left)
        self.frame(3)
        n = round(seconds * FPS)
        for i in range(1, n + 1):
            at = ease(i / n) * (len(points) - 1)
            k = min(int(at), len(points) - 2)
            self.mouse = points[k] + (points[k + 1] - points[k]) * (at - k)
            self._send(QEvent.Type.MouseMove, Qt.MouseButton.NoButton, left)
            self.frame()
        self.frame(3)
        self._send(QEvent.Type.MouseButtonRelease, left,
                   Qt.MouseButton.NoButton)
        self.frame(4)

    def double_click(self, to, seconds: float = 0.5):
        self.click(to, seconds)
        left = Qt.MouseButton.LeftButton
        self._send(QEvent.Type.MouseButtonDblClick, left, left)
        self._send(QEvent.Type.MouseButtonRelease, left,
                   Qt.MouseButton.NoButton)
        self.frame(4)

    # ---------------------------------------------------------- the keyboard
    def key(self, code, text: str = ""):
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            self.app.sendEvent(self.line, QKeyEvent(kind, code, NONE, text))

    def type(self, text: str, per_key: int = 0, hold: float = 0.2):
        """Type into the command line and press Enter. A number comes in one
        go: on the way to 60 the preview would show a 6."""
        per_key = per_key or self.pace
        whole = text[0].isdigit() and text[-1].isdigit()
        for i, ch in enumerate(text):
            self.key(Qt.Key.Key_unknown, ch)
            self.keys, self.keys_alpha = text[:i + 1], 1.4
            if not whole:
                self.frame(per_key)
        if whole:
            self.frame(per_key * len(text))
        self.wait(hold)
        self.enter()

    def press(self, name: str):
        """A function key, such as F5, lit on the row of keys shown."""
        self.lit = name
        self.frame(3)
        self.key(getattr(Qt.Key, f"Key_{name}"))

    def press_button(self, button, seconds: float = 0.5):
        """Go to a button of the window and click it."""
        self.move(QPointF(button.mapTo(
            self.window, button.rect().center())), seconds)
        self.down = 1.0
        button.click()
        self.frame(6)

    def enter(self):
        self.key(Qt.Key.Key_Return, "\r")
        self.frame(4)

    # ------------------------------------------------------------ the titles
    def say(self, text: str, seconds: float = 0.4):
        self.title = text
        n = round(seconds * FPS)
        for i in range(1, n + 1):
            self.title_alpha = i / n
            self.frame()

    def unsay(self):
        self.title_alpha = 0.0

    def fade_out(self, seconds: float = 0.6):
        if self.black >= 1:
            return
        n = round(seconds * FPS)
        for i in range(1, n + 1):
            self.black = ease(i / n)
            self.frame()

    def fade_in(self, seconds: float = 0.4):
        n = round(seconds * FPS)
        for i in range(1, n + 1):
            self.black = 1 - ease(i / n)
            self.frame()

    def open(self, name: str):
        """One of the shipped examples, opened in the dark."""
        self.fade_out(0.4)
        self.unsay()
        self.keys_alpha = 0.0
        self.window.selection.clear()
        self.window._open_path(os.path.join(
            ROOT, "blackbyrd3d", "examples", name))
        self.settle(2.0)
        self.vp = self.hand_on = self.window.viewport

    def intro(self, seconds: float = 1.2, over: float = 0.6):
        """The splash screen to begin with, which is what a player shows
        before it plays, dissolving into the window. Without the address,
        which the player's controls would cover."""
        self.card = self._splash(99.0, site=False)
        for _ in range(round(seconds * FPS)):
            self.put(self.card)
        n = round(over * FPS)
        for i in range(1, n + 1):
            self.card_alpha = 1 - ease(i / n)
            self.frame()

    def logo(self, seconds: float = 4.5):
        """The splash screen, filling the picture, as the closing card."""
        for i in range(1, round(seconds * FPS) + 1):
            self.put(self._splash(i / FPS))

    def _splash(self, t: float, site: bool = True) -> QImage:
        """The splash screen `t` seconds after it began to appear."""
        from blackbyrd3d.media.endcard import SITE
        from blackbyrd3d.ui import brand, splash
        k = H / splash._H
        wide = W / k
        ground = QLinearGradient(0, 0, 0, H)
        ground.setColorAt(0, splash._BG_TOP)
        ground.setColorAt(1, splash._BG_BOT)
        mono = QFont("Consolas")
        mono.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.6)
        word_w = brand.WORDMARK_SIZE[0] * splash._WORD_H \
            / brand.WORDMARK_SIZE[1]

        def shown(begin, over=0.7):
            return ease(max(0.0, min(1.0, (t - begin) / over)))

        img = QImage(W, H, QImage.Format.Format_RGB888)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(img.rect(), ground)
        p.scale(k, k)
        p.setOpacity(shown(0.1))
        splash.paint_mark(p, (wide - splash._MARK) / 2, 14, splash._MARK)
        p.setOpacity(shown(0.5))
        splash.paint_wordmark(p, (wide - word_w) / 2, splash._WORD_TOP,
                              splash._WORD_H)
        p.setOpacity(shown(0.9))
        p.setPen(splash._MUTED)
        for text, y, px in (("LINUX   \u00b7   WINDOWS   \u00b7   MACOS",
                             266, 10), (SITE if site else "", 286, 8)):
            mono.setPixelSize(px)
            p.setFont(mono)
            p.drawText(QRectF(0, y, wide, 16),
                       Qt.AlignmentFlag.AlignCenter, text)
        p.setOpacity(1.0)
        p.fillRect(QRectF(20, splash._H - 4, (wide - 40) * shown(0.2, 2.2),
                          2), splash._GOLD)
        p.end()
        return img

    def close(self) -> str:
        path = self.writer.close()
        print(f"{path}: {self.frames / FPS:.1f} s", flush=True)
        return path


def polar(radius: float, degrees: float, z: float = 0.0) -> tuple:
    a = math.radians(degrees)
    return radius * math.cos(a), radius * math.sin(a), z
