"""Byrdie's tips: a card in the window's corner that points at a feature.

Each launch shows the next tip, glowing at the thing it talks about. Next
tip steps through them, No more tips turns them off for good, the cross
only for now. Help > Tips brings the card back on demand.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QByteArray, QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer,
)
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QRegion
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
    QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from .card_dialog import STYLE

GOLD = "#e6bd67"

# Byrdie, from the open.svg artwork. Its clipPath is left out: Qt's SVG
# renderer paints a clip rectangle as a black box.
_SVG = (
    '<svg viewBox="0 0 4267 4267" xmlns="http://www.w3.org/2000/svg" '
    'style="fill-rule:evenodd;clip-rule:evenodd;stroke-linejoin:round;"><g>'
    '<path d="M-41.378,1953.02c66.795,-405.149 286.185,-761.446 546.634,-991.82c573.306,-631.272 1931.53,-559.29 2434.88,129.026l17.475,19.743l-137.474,61.636l-151.433,-158.732c-469.96,-516.078 -1581.64,-455.661 -1992.89,108.32c-105.77,117.674 -199.096,262.716 -263.637,428.024l-40.987,120.495c-47.889,163.947 -66.257,342.209 -50.624,517.31c-251.35,-100.242 -520.472,-114.797 -748.11,-69.983l-177.398,45.706l563.57,-209.725Z" style="fill:#4a4d55;fill-rule:nonzero;"/>'
    '<path d="M2484.99,2528.54c203.786,614.549 132.017,1282.17 -96.288,1777.54c-331.325,880 -1512.93,1628.56 -2562.59,1451.14c540.78,14.385 1191.34,-231.041 1639.33,-679.034c447.993,-447.993 693.418,-1098.57 679.033,-1639.33c0.028,-153.645 -15.292,-313.851 -49.093,-475.786c-91.201,-500.006 173.627,-1045.07 531.185,-1288.55l287.674,-113.791c-207.486,253.787 -372.185,591.957 -429.257,967.812Z" style="fill:#3e4149;fill-rule:nonzero;"/>'
    '<path d="M-934.77,5241.11c-1034.76,305.346 -2311.54,323.303 -3504.21,-105.713c1498.44,-77.821 2879.94,-774.825 3777.47,-1667.44c-1004.66,804.63 -2253.5,1224.38 -3380.99,1273.49l-502.543,2.707c1024.09,-1016.78 2323.85,-1919.28 3822.08,-2534.39c98.173,-43.722 198.075,-74.079 295.412,-92.73c277.129,-55.925 618.885,-18.382 910.03,146.77c365.056,197.48 606.513,578.267 665.442,921.383c103.403,436.201 -93.014,1042.22 -524.227,1339.23c-502.259,330.517 -1035.78,566.447 -1558.47,716.69Z" style="fill:#3e4149;fill-rule:nonzero;"/>'
    '<path d="M412.648,1549.03c-0,0 -244.703,-221.355 -49.25,-444.54c45.476,-51.929 93.165,-99.891 142.317,-143.366c573.199,-631.154 1931.17,-559.186 2434.42,129.001l17.472,19.74l-137.448,61.624l-151.405,-158.702c-469.872,-515.981 -1581.34,-455.575 -1992.52,108.3c-105.749,117.652 -199.058,262.666 -263.587,427.943Z" style="fill:#4a4d55;fill-rule:nonzero;"/>'
    '<path d="M4021.75,1289.48c-453.544,206.596 -924.997,362.025 -1446.98,373.091c22.186,-84.95 -5.576,-202.376 -82.531,-272.037c213.704,5.903 1253.92,-107.565 1529.51,-101.054Z" style="fill:#d9a441;stroke:#d9a441;stroke-width:21.68px;"/>'
    '<path d="M2775.14,1195.01c14.82,-8.044 29.83,-15.892 45.02,-23.541l-0.002,-0l63.516,-141.21l2.535,-0.644c431.988,-109.491 875.144,-72.503 1235.32,53.328l-0.005,0.002c-360.163,-125.828 -803.319,-162.816 -1235.31,-53.325l-2.531,0.644l-63.516,141.21l0.002,-0l-45.028,23.536Z" style="fill:#d9a441;stroke:#d9a441;stroke-width:24.12px;"/>'
    '<path d="M2775.14,1195.01l45.028,-23.536l-0.002,-0l63.516,-141.21l2.531,-0.644c431.988,-109.491 875.144,-72.503 1235.31,53.325l-0.009,0.004c-523.487,10.399 -1081.54,105.011 -1629.27,304.99l-0.001,-0.001l23.817,-19.53l14.582,-11.877l23.071,-17.833l14.655,-11.26l24.449,-17.795l14.525,-10.517l26.139,-17.888l14.054,-9.577l28.429,-18.26l12.954,-8.291l32.064,-19.284l10.481,-6.288l39.745,-22.322l3.934,-2.206Z" style="fill:#debf6d;stroke:#debf6d;stroke-width:24.12px;"/>'
    '<circle cx="1918.09" cy="1173.27" r="241.19" style="fill:none;stroke:#debf6d;stroke-width:107.53px;stroke-linejoin:miter;"/>'
    '</g></svg>'
)


# --------------------------------------------------------------- targets
#
# Each returns the rectangle to glow (window coordinates) and where the
# card's top-left goes, or None when the thing is not on screen.

def _rect_of(window, widget) -> QRect:
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())


def _toolbar(window):
    bar = getattr(window, "_tools_toolbar", None)
    if bar is None or not bar.isVisible():
        return None
    # inset on both sides alike: the bar starts at the window's edge
    r = _rect_of(window, bar).adjusted(7, 0, -7, -50)
    return r, QPoint(r.right() + 25, r.top() + 40)


def _tool_variant(window):
    bar = getattr(window, "_tools_toolbar", None)
    if bar is None or not bar.isVisible():
        return None
    buttons = [b for b in bar.findChildren(QToolButton)
               if b.isVisible() and b.contextMenuPolicy()
               == Qt.ContextMenuPolicy.CustomContextMenu]
    if not buttons:
        return None
    r = _rect_of(window, buttons[min(2, len(buttons) - 1)])
    left = _rect_of(window, bar).right()
    return r, QPoint(left + 16, r.center().y() - 50)


def _view_title(window):
    from ..app import _ViewportTitleBar
    bars = [t for t in window.findChildren(_ViewportTitleBar) if t.isVisible()]
    if not bars:
        return None
    r = _rect_of(window, bars[0].button)
    return r, QPoint(r.left(), r.bottom() + 16)


def _view_strip(window):
    strip = getattr(window, "view_strip", None)
    if strip is None or not strip.isVisible():
        return None
    r = _rect_of(window, strip).adjusted(3, 1, -3, -1)
    # as far right as the window lets the card go, under the strip
    return r, QPoint(window.width(), r.bottom() + 16)


def _tab_on_show(window) -> QRect:
    tabs = window._lists_title.tabs
    tab = tabs.tabRect(tabs.currentIndex())
    return QRect(tabs.mapTo(window, tab.topLeft()), tab.size())


def _beside_lists(window, r):
    """`r` to glow, and the card beside the list panel, level with its
    first rows: the same spot for every tip about it."""
    side = _rect_of(window, window._lists)
    card = window._tip_card
    x = side.left() - card.width() - 16
    return r, QPoint(x if x >= 8 else side.right() + 16,
                     side.top() + 36 - card.height() // 2)


def _structure_tab(window):
    """The tree's first row with all it holds, or the tab over an empty
    one."""
    panel = getattr(window, "structure_panel", None)
    if panel is None or not panel.isVisible():
        return None
    tree = panel.tree
    item = tree.topLevelItem(0)
    if item is None:
        return _beside_lists(window, _tab_on_show(window))
    r = tree.visualItemRect(item)
    if item.isExpanded():
        for i in range(item.childCount()):
            r = r.united(tree.visualItemRect(item.child(i)))
    view = tree.viewport()
    r.setLeft(0)
    r.setRight(view.width())
    r = r.intersected(view.rect())
    return _beside_lists(window, QRect(view.mapTo(window, r.topLeft()),
                                       r.size()).adjusted(6, 0, -6, 0))


_structure_tab.sample = "group"
_structure_tab.page = "Structure"


def _joints_tab(window):
    """The first joint's row, or the tab while there is no joint."""
    panel = getattr(window, "joints_panel", None)
    if panel is None or not panel.isVisible():
        return None
    row = next((panel.rows[j.id] for j in window.scene.joints
                if j.id in panel.rows), None)
    return _beside_lists(window, _tab_on_show(window) if row is None else
                         _rect_of(window, row).adjusted(6, 4, -6, -4))


_joints_tab.sample = "drawer"
_joints_tab.page = "Joints"


def _play_button(window):
    """The Joints panel's Play."""
    panel = getattr(window, "joints_panel", None)
    if panel is None or not panel.isVisible():
        return None
    return _beside_lists(window, _rect_of(window, panel.play_button)
                         .adjusted(-3, -3, 3, 3))


_play_button.sample = "motor"
_play_button.page = "Joints"


def _units_button(window):
    status = getattr(window, "_status_line", None)
    button = getattr(status, "units_button", None)
    if button is None or not button.isVisible():
        return None
    r = _rect_of(window, button)
    # right-aligned, just above the button
    return r, QPoint(window.width(), r.top() - 20 - (_Byrd.H + 22))


def _menu_entries(title, first, last=None):
    """The menu `title` pictured open, glowing from `first` to `last`."""
    def label(action):
        return action.text().replace("&", "").removesuffix("...")

    def where(window):
        menus = getattr(window, "_menus", ())
        menu = next((m for m in menus
                     if m.title().replace("&", "") == title), None)
        if menu is None:
            return None
        names = [label(a) for a in menu.actions()]
        if first not in names or (last or first) not in names:
            return None
        bar = window.menuBar()
        at = bar.actionGeometry(menu.menuAction()).bottomLeft()
        origin = bar.mapTo(window, at)
        actions = menu.actions()
        entry = menu.actionGeometry(actions[names.index(first)]).united(
            menu.actionGeometry(actions[names.index(last or first)]))
        entry = entry.translated(origin)
        y = entry.center().y() - int(_Byrd.H * _Byrd.BEAK[1]) - 21
        return entry, QPoint(origin.x() + menu.sizeHint().width() + 14, y), \
            (menu, origin)
    return where


def _keys(*keys, cube=False, sample=None):
    """Keycaps on the card itself, which sits at the top middle of the
    viewports. With `cube`, an empty drawing gets a cube to look at,
    with `sample` another of TipCard's samples."""
    def where(window):
        area = getattr(window, "viewport_area", None)
        if area is None or not area.isVisible():
            return None
        r = _rect_of(window, area)
        return None, QPoint(r.center().x(), r.top() + 24)
    where.keys = keys
    where.sample = "cube" if cube else sample
    return where


def _middle(window):
    area = getattr(window, "viewport_area", None)
    if area is None or not area.isVisible():
        return None
    r = _rect_of(window, area)
    return None, QPoint(r.center().x(), r.center().y() - 120)


ISSUES = "https://github.com/JonasPedrotti/Blackbyrd3D/issues"

TIPS = [
    ("<b>F1 to F4</b> switch the view.",
     _keys(("F1", "Top"), ("F2", "Front"), ("F3", "Right"),
           ("F4", "Perspective"))),
    ("<b>Right-click here</b> to show or hide tools.", _toolbar),
    ("<b>Right-click a tool</b> to run its variant. "
     "<b>Hover</b> to see what it is.", _tool_variant),
    ("<b>Right-click the view title</b> to change view or display.",
     _view_title),
    ("<b>F5 to F9</b> switch how the model is shown.",
     _keys(("F5", "Wireframe"), ("F6", "Ghosted"), ("F7", "Shaded"),
           ("F8", "Plaster"), ("F9", "Plaster Color"), cube=True)),
    ("<b>Ctrl+Shift+click</b> picks a single face, edge or corner. "
     "<b>Try it</b> on a solid.",
     _keys(("Ctrl", "Hold"), ("Shift", "Hold"), ("Click", "Face or edge"),
           cube=True)),
    ("<b>Click a curve</b> to see its control points.<br>"
     "Point at the curve, then <b>double-click or Alt+click</b> to add "
     "one there.",
     _keys(("Click", "Show points"), ("2x", "Add a point"),
           ("Alt", "Or Alt+click"), sample="curve")),
    ("<b>Up here</b>: view, zoom, hide and lock. "
     "<b>Right-click</b> for show and unlock.", _view_strip),
    ("<b>Structure</b> shows your blocks and groups as a tree.<br>"
     "<b>Click a row</b> to select it.", _structure_tab),
    ("<b>Joints</b> let parts turn and slide.<br>Join two with Hinge or "
     "Slider, then <b>drag here</b> to move them.", _joints_tab),
    ("<b>Motors</b> run joints by themselves.<br>Set <b>Motor</b> under "
     "a joint's limits, then <b>click Play</b>.", _play_button),
    ("<b>Click here</b> to change the units of the drawing.",
     _units_button),
    ("<b>Shortcuts</b>: give any command your own key.",
     _menu_entries("Tools", "Shortcuts")),
    ("<b>Aliases</b>: Set a short name for any command.",
     _menu_entries("Tools", "Aliases")),
    ("<b>Good luck on your flight!</b> Something not working? "
     f"<a href=\"{ISSUES}\" style=\"color:{GOLD}\">Open an issue</a>.",
     _middle),
]


# --------------------------------------------------------------- pieces

class _Byrd(QLabel):
    W = H = 136
    BEAK = (4110 / 4267, 1190 / 4267)   # the beak's gap, of the artwork

    def __init__(self, parent):
        super().__init__(parent)
        dpr = 2
        img = QImage(self.W * dpr, self.H * dpr,
                     QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        QSvgRenderer(QByteArray(_SVG.encode())).render(
            p, QRectF(0, 0, img.width(), img.height()))
        p.end()
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        self.setPixmap(pm)
        self.setFixedSize(self.W, self.H)


class _Speech(QWidget):
    """A bubble whose tail points left, at Byrdie's beak."""
    TAIL = 10
    PAD = 14

    def __init__(self, parent):
        super().__init__(parent)
        self.tail_y = 0
        lay = QHBoxLayout(self)
        lay.setContentsMargins(self.TAIL + self.PAD, 10, self.PAD, 10)
        self.label = QLabel(self)
        self.label.setStyleSheet("color:#e8e8ea; font-size:14px;")
        self.label.setOpenExternalLinks(True)
        lay.addWidget(self.label)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(self.TAIL, 0.5, -0.5, -0.5)
        body = QPainterPath()
        body.addRoundedRect(r, 9, 9)
        tail = QPainterPath()
        tail.moveTo(r.left() + 1, self.tail_y - 7)
        tail.lineTo(0, self.tail_y)
        tail.lineTo(r.left() + 1, self.tail_y + 7)
        tail.closeSubpath()
        p.setPen(QPen(QColor("#55565e"), 1))
        p.setBrush(QColor("#3a3b41"))
        p.drawPath(body.united(tail))


def _paint_glow(p: QPainter, rect: QRectF):
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for width, alpha in ((10, 40), (6, 80), (2.5, 255)):
        c = QColor(GOLD)
        c.setAlpha(alpha)
        p.setPen(QPen(c, width))
        p.drawRoundedRect(rect, 7, 7)


class _Glow(QWidget):
    """A gold ring around what the tip is about; clicks pass through."""
    PAD = 6

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def ring(self, rect: QRect):
        self.setGeometry(rect.adjusted(-self.PAD, -self.PAD,
                                       self.PAD, self.PAD))

    def paintEvent(self, ev):
        _paint_glow(QPainter(self), QRectF(self.rect()).adjusted(5, 5, -5, -5))


class _MenuPicture(QLabel):
    """The Tools menu as it looks open, with its entry glowing: a picture,
    because a real open menu would swallow the click on Next tip."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def show_menu(self, menu, origin: QPoint, entry: QRect):
        from .popups import RADIUS, SHADOW
        menu.ensurePolished()
        menu.adjustSize()
        # Only the menu's box: around it is the margin its shadow is drawn
        # in, which comes out solid in a picture.
        shot = menu.grab()
        dpr = shot.devicePixelRatio()
        box = QRect(QPoint(0, 0), menu.size()).adjusted(
            SHADOW, SHADOW, -SHADOW, -SHADOW)
        picture = QPixmap(box.size() * dpr)
        picture.setDevicePixelRatio(dpr)
        picture.fill(Qt.GlobalColor.transparent)
        p = QPainter(picture)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, box.width(), box.height()),
                            RADIUS, RADIUS)
        p.setClipPath(clip)
        p.drawPixmap(-SHADOW, -SHADOW, shot)
        p.setClipping(False)
        _paint_glow(p, QRectF(entry.translated(-origin - box.topLeft()))
                    .adjusted(1, 1, -1, -1))
        p.end()
        self.setPixmap(picture)
        # where the real menu's box would open: popups.py moves the menu
        # up and left by its margin, less the shadow's drop
        self.setGeometry(QRect(origin + QPoint(0, 2), box.size()))


class _KeysPicture(QWidget):
    """A row of keycaps, each with what it does underneath."""
    CELL = 112
    KEY = QSize(76, 64)
    PAD = 0
    LABEL = 22

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.keys = ()

    def show_keys(self, keys):
        self.keys = keys
        self.setFixedSize(len(keys) * self.CELL,
                          self.KEY.height() + 6 + self.LABEL)
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        key_font = QFont(self.font())
        key_font.setPixelSize(20)
        key_font.setBold(True)
        label_font = QFont(self.font())
        label_font.setPixelSize(13)
        kw, kh = self.KEY.width(), self.KEY.height()
        for i, (key, label) in enumerate(self.keys):
            x = self.PAD + i * self.CELL + (self.CELL - kw) / 2
            y = self.PAD
            # the cap: a dark base, a lighter face set in from its top
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#1b1c1f"))
            p.drawRoundedRect(QRectF(x, y + 4, kw, kh - 4), 9, 9)
            p.setBrush(QColor("#4a4b52"))
            p.drawRoundedRect(QRectF(x, y, kw, kh - 6), 9, 9)
            face = QRectF(x + 6, y + 4, kw - 12, kh - 18)
            p.setBrush(QColor("#5a5b63"))
            p.drawRoundedRect(face, 6, 6)
            p.setPen(QPen(QColor(GOLD), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(x, y, kw, kh), 9, 9)
            p.setFont(key_font)
            p.setPen(QColor("#f2f2f4"))
            p.drawText(face, Qt.AlignmentFlag.AlignCenter, key)
            p.setFont(label_font)
            p.setPen(QColor("#c9cad0"))
            p.drawText(QRectF(self.PAD + i * self.CELL, y + kh + 6,
                              self.CELL, self.LABEL),
                       Qt.AlignmentFlag.AlignHCenter
                       | Qt.AlignmentFlag.AlignTop, label)


# ----------------------------------------------------------------- card

def _without(joints, ids) -> list:
    """The joints that have none of the objects `ids` as a part."""
    return [j for j in joints if j.part.id not in ids and j.base.id not in ids]


class TipCard(QFrame):
    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.index = 0
        self.setObjectName("card")
        self.setStyleSheet(STYLE)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(20)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 90))
        self.setGraphicsEffect(shadow)

        self.glow = _Glow(window)
        self.menu_picture = _MenuPicture(window)
        self.glow.hide()
        self.menu_picture.hide()
        self._sample = None         # (which, object ids, layer id)
        self._lists_before = None   # (page, dock hidden) before a tip's

        self.byrd = _Byrd(self)
        col = QVBoxLayout(self)
        col.setSpacing(16)
        self.keys_picture = _KeysPicture(self)
        self.keys_picture.hide()
        col.addWidget(self.keys_picture, 0, Qt.AlignmentFlag.AlignLeft)
        self.speech = _Speech(self)
        col.addWidget(self.speech, 0, Qt.AlignmentFlag.AlignLeft)

        foot = QHBoxLayout()
        self.counter = QLabel(self)
        self.counter.setStyleSheet("color:#8d8e93; font-size:12px;")
        self.btn_off = QPushButton("No more tips", self)
        self.btn_off.setStyleSheet("background:transparent; border:none; "
                                   "color:#8d8e93; padding:6px 10px;")
        self.btn_off.clicked.connect(self.no_more)
        self.btn_next = QPushButton("Next tip", self)
        self.btn_next.setObjectName("primaryButton")
        self.btn_next.clicked.connect(self.next_tip)
        foot.addSpacing(_Speech.TAIL + _Speech.PAD)   # under the bubble's text
        foot.addWidget(self.counter)
        foot.addStretch(1)
        foot.addWidget(self.btn_off)
        foot.addSpacing(6)
        foot.addWidget(self.btn_next)
        col.addLayout(foot)
        self._col = col

        self.btn_close = QPushButton("✕", self)
        self.btn_close.setObjectName("closeX")
        self.btn_close.setFixedSize(30, 30)
        self.btn_close.clicked.connect(self.dismiss)

        window.installEventFilter(self)

    # -- showing

    def show_tip(self, index: int):
        self.index = index % len(TIPS)
        text, where = TIPS[self.index]
        self.speech.label.setText(text)
        keys = getattr(where, "keys", None)
        self.keys_picture.setVisible(bool(keys))
        if keys:
            self.keys_picture.show_keys(keys)
        self._show_sample(getattr(where, "sample", None))
        self._show_page(getattr(where, "page", None))
        self.counter.setText(f"{self.index + 1}/{len(TIPS)}")
        self.btn_next.setText("Got it" if self._last() else "Next tip")
        # the farewell closes with Got it alone
        self.btn_off.setVisible(not self._last())
        self.btn_close.setVisible(not self._last())
        cfg = getattr(self.window_, "cfg", None)
        if cfg is not None:
            cfg.set("tips", "next", (self.index + 1) % len(TIPS))
        self._layout_card()
        self.show()
        self._place()
        QTimer.singleShot(0, self._place)   # a panel just opened is laid out

    def _last(self) -> bool:
        return self.index == len(TIPS) - 1

    def next_tip(self):
        if self._last():
            self.no_more()     # seen them all: Help > Tips still has them
        else:
            self.show_tip(self.index + 1)

    def dismiss(self):
        self.glow.hide()
        self.menu_picture.hide()
        self._show_sample(None)
        self._show_page(None)
        self.hide()

    def _show_sample(self, which):
        """Something to try the tip on, in an empty drawing only. It stays
        while the next tip wants the same."""
        if self._sample is not None and self._sample[0] == which:
            return
        if (which == "motor" and self._sample is not None
                and self._sample[0] == "drawer"):
            self._give_motor()
            self._sample = ("motor", *self._sample[1:])
            return
        self._remove_sample()
        scene = getattr(self.window_, "scene", None)
        if which is None or scene is None or scene.all():
            return
        add = {"cube": self._add_cube, "group": self._add_group,
               "drawer": self._add_drawer, "motor": self._add_motor,
               "curve": self._add_curve}[which]
        self._sample = (which, *add(scene))

    def _show_page(self, page):
        """The list tab its tip is about in view, "Structure" or "Joints",
        and with None the list as it was before."""
        window = self.window_
        title = getattr(window, "_lists_title", None)
        if title is None:
            return
        if page is not None:
            if self._lists_before is None:
                self._lists_before = (title.tabs.currentIndex(),
                                      window._layer_dock.isHidden())
            if page == "Joints":
                window.show_joints()
                return
            window.show_structure()
            if self._sample is not None:
                window.structure_panel.catch_up()
                window.structure_panel.unfold_all()
        elif self._lists_before is not None:
            before, hidden = self._lists_before
            self._lists_before = None
            if window._lists.currentWidget() in (window.structure_panel,
                                                 window.joints_panel):
                title.show_page(before)
            window._layer_dock.setHidden(hidden)
        window.joints_panel.refresh()       # its tab goes with the last joint

    @staticmethod
    def _add_cube(scene):
        """A cube, and under it a plane on a layer of its own colour, which
        Plaster Color tells apart and Plaster does not."""
        from ..core import geometry
        cube = scene.add(geometry.make_box((-5, -5, 0), 10, 10, 10),
                         name="Byrdie's cube")
        layer = scene.layers.create("Byrdie's plane", (0.40, 0.70, 0.95))
        plane = scene.add(geometry.planar_face(geometry.make_rectangle(
            (-20, -20, 0), (20, 20, 0))), name="Byrdie's plane",
            layer_id=layer.id)
        scene.notify("layers")
        return [cube.id, plane.id], layer.id

    @staticmethod
    def _add_curve(scene):
        """A polyline with its control points on, just in front of the
        origin, where the card leaves most of it in sight."""
        from ..core import geometry
        curve = scene.add(geometry.make_polyline(
            [(-20, -10, 0), (-8, 0, 0), (6, -10, 0), (20, 0, 0)]),
            name="Byrdie's polyline")
        scene.cv_enabled.add(curve.id)
        return [curve.id], None

    @staticmethod
    def _add_cabinet(scene):
        """A cabinet with its drawer shut."""
        from ..core import geometry as g
        cabinet = scene.add(g.boolean_difference(
            g.make_box((-7, -6, 0), 14, 12, 9),
            g.make_box((-6, -7, 1), 12, 12, 7)), name="Byrdie's cabinet")
        tray = g.boolean_difference(
            g.make_box((-5.9, -6, 1.1), 11.8, 10.9, 6.8),
            g.make_box((-5.1, -5.2, 1.9), 10.2, 9.3, 8))
        layer = scene.layers.create("Byrdie's drawer", (0.40, 0.70, 0.95))
        drawer = scene.add(g.boolean_union(
            tray, g.make_box((-2, -6.8, 4.1), 4, 0.8, 0.8)),
            name="Byrdie's drawer", layer_id=layer.id)
        scene.notify("layers")
        return cabinet, drawer, layer.id

    def _add_group(self, scene):
        """The cabinet as one group, the drawer half open."""
        import uuid
        import numpy as np
        cabinet, drawer, layer_id = self._add_cabinet(scene)
        out = np.eye(4)
        out[1, 3] = -4.5
        scene.move([drawer.id], out)
        ids = [cabinet.id, drawer.id]
        scene.update_many(ids, group_id=uuid.uuid4().hex[:8])
        return ids, layer_id

    def _add_drawer(self, scene):
        """The same on a slider. No group: a joint cannot move parts that
        are in one."""
        from ..core import joints
        cabinet, drawer, layer_id = self._add_cabinet(scene)
        joint = joints.add(scene, joints.SLIDER, drawer.id, cabinet.id,
                           (0, -6, 4.5), (0, -1, 0))
        joints.change(scene, joint.id, name="Drawer", low=0.0, high=9.0,
                      home=4.5)
        joints.all_home(scene)
        return [cabinet.id, drawer.id], layer_id

    def _add_motor(self, scene):
        """The drawer on its slider with a motor, to open and shut."""
        out = self._add_drawer(scene)
        self._give_motor()
        return out

    def _give_motor(self):
        from ..core import joints
        scene = self.window_.scene
        joints.change(scene, scene.joints[-1].id, motor=(6.0, ""))

    def _remove_sample(self):
        if self._sample is None:
            return
        _which, ids, layer_id = self._sample
        self._sample = None
        scene = self.window_.scene
        active = self.window_.processor.active
        if active is not None and active.name in ("pose", "play"):
            self.window_.processor.cancel()
        self.window_.selection.live_preview = None
        scene.joints = _without(scene.joints, ids)
        self.window_.selection.set_subobjects(
            e for e in self.window_.selection.subobjects if e[0] not in ids)
        self._forget_sample(ids, layer_id)
        scene.cv_enabled.difference_update(ids)
        scene.remove_many(ids)
        if any(la.id == layer_id for la in scene.layers.all()):
            if scene.layers.current_id == layer_id:
                scene.layers.current_id = scene.layers.all()[0].id
            scene.remove_layer(layer_id)
            scene.notify("layers")

    def _forget_sample(self, ids, layer_id):
        """Take the sample out of the undo steps made by trying things on it,
        or undo would bring it back."""
        for snap in self.window_.history.snapshots():
            if "objects" not in snap:
                continue
            for obj_id in ids:
                snap["objects"].pop(obj_id, None)
            snap["order"] = [i for i in snap["order"] if i not in ids]
            snap["joints"] = _without(snap["joints"], ids)
            layers = snap["layers"]
            if layer_id in layers["layers"]:
                del layers["layers"][layer_id]
                layers["order"] = [i for i in layers["order"]
                                   if i != layer_id]
                if layers["current"] == layer_id:
                    layers["current"] = layers["order"][0]

    def no_more(self):
        cfg = getattr(self.window_, "cfg", None)
        if cfg is not None:
            cfg.set("tips", "enabled", False)
        self.dismiss()

    def _layout_card(self):
        right = 18
        card_h = _Byrd.H + 22
        if self.keys_picture.isVisibleTo(self):
            card_h += self.keys_picture.height() + self._col.spacing()
        beak_x = 1 + _Byrd.W * _Byrd.BEAK[0]
        beak_y = card_h - _Byrd.H + _Byrd.H * _Byrd.BEAK[1]
        # measured anew for this tip's text, not the last one's
        self.speech.layout().invalidate()
        self._col.invalidate()
        self.speech.adjustSize()
        bubble_h = self.speech.sizeHint().height()
        top = beak_y - bubble_h / 2
        if self.keys_picture.isVisibleTo(self):
            top -= self.keys_picture.height() + self._col.spacing()
        self._col.setContentsMargins(int(beak_x) + 10, int(top), right, 18)
        self.setFixedHeight(card_h)
        self.setMinimumWidth(0)
        self.setMaximumWidth(16777215)
        self.adjustSize()
        self._col.activate()

        byrd_y = card_h - _Byrd.H - 1
        self.byrd.move(1, byrd_y)
        # inside the card's rounded corner
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(1, 1, self.width() - 2, card_h - 2), 10, 10)
        clip.translate(-1, -byrd_y)
        self.byrd.setMask(QRegion(clip.toFillPolygon().toPolygon()))
        self.byrd.raise_()
        self.btn_close.move(self.width() - right - 30 + 6, 6)
        self.btn_close.raise_()
        self.speech.tail_y = int(beak_y) - self.speech.y()
        self.speech.update()

    def _place(self):
        """Put the card beside what the tip is about, all inside the
        window; again whenever the window changes size."""
        if not self.isVisible():
            return
        found = TIPS[self.index][1](self.window_)
        self.glow.hide()
        self.menu_picture.hide()
        if found is None:
            pos = QPoint(90, 90)
        else:
            rect, pos, *extra = found
            if rect is None:
                # centred on `pos`, as the keycap tips want it
                pos = QPoint(pos.x() - self.width() // 2, pos.y())
            elif extra:
                self.menu_picture.show_menu(extra[0][0], extra[0][1], rect)
                self.menu_picture.show()
                self.menu_picture.raise_()
            else:
                self.glow.ring(rect)
                self.glow.show()
                self.glow.raise_()
        win = self.window_.rect()
        x = min(max(pos.x(), 8), win.width() - self.width() - 8)
        y = min(max(pos.y(), 8), win.height() - self.height() - 8)
        self.move(x, y)
        self.raise_()

    def eventFilter(self, obj, ev):
        if obj is self.window_ and ev.type() == QEvent.Type.Resize:
            self._place()
        return False


# --------------------------------------------------------------- launch

def should_show(window) -> bool:
    """On launch, unless turned off or nobody is looking (tests, headless)."""
    import os
    if os.environ.get("BYRD3D_NO_WELCOME") == "1":
        return False
    if QApplication.platformName() in ("offscreen", "minimal", "vnc"):
        return False
    return window.cfg.get("tips", "enabled", default=True) is not False


def show_tips(window, index: int | None = None) -> TipCard:
    """Open the card, on `index` or on the tip after the last one seen."""
    card = getattr(window, "_tip_card", None)
    if card is None:
        card = window._tip_card = TipCard(window)
    if index is None:
        index = window.cfg.get("tips", "next", default=0) or 0
    card.show_tip(int(index))
    return card
