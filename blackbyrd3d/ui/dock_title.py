"""A side panel's title bar: its icon, its name, and float and close.

Qt's own dock title is text and nothing else. Properties and Layers sit
stacked in one column, and Properties can show a layer, so each panel says
which it is with a mark as well as a word, the way the layer tab in
Properties carries the Layers panel's mark.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QDockWidget, QHBoxLayout, QLabel, QTabBar,
                               QToolButton, QWidget)

from . import theme

_QSS = (
    "#dockTitle { background: #2e2f34; border-bottom: 1px solid #1b1c1f; }"
    # transparent, or the app theme's panel grey shows as a box behind each
    "#dockTitle QLabel { color: #9a9b9e; font-size: 12px;"
    " background: transparent; }"
    "#dockTitle QToolButton { color: #77787e; border: none; padding: 0 3px;"
    " background: transparent; }"
    "#dockTitle QToolButton:hover { color: #e8e9ea; }"
    "#dockTitle QTabBar { background: transparent; font-size: 12px; }"
    "#dockTitle QTabBar::tab { background: transparent; color: #9a9b9e;"
    " padding: 3px 8px; margin: 0; border: none;"
    " border-bottom: 2px solid transparent; max-width: 150px; }"
    "#dockTitle QTabBar::tab:selected { color: #e8e9ea;"
    f" border-bottom-color: {theme.ACCENT}; }}"
    "#dockTitle QTabBar::tab:hover:!selected { color: #cfd0d2; }"
)


class DockTitleBar(QWidget):
    """Icon, name, then whatever a subclass puts in `row`, then the dock's
    close button when it can be closed. A panel floats by dragging or by a
    double-click on its title."""

    def __init__(self, icon, title: str, dock: QDockWidget | None = None):
        super().__init__()
        self._dock = dock
        self._close_when_floating = False
        self.setObjectName("dockTitle")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_QSS)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(8, 0, 4, 0)
        self.row.setSpacing(6)
        self.icon = QLabel()
        self.icon.setPixmap(icon)
        self.title = QLabel(title)
        self.row.addWidget(self.icon)
        self.row.addWidget(self.title)
        # Room for a subclass's widgets, then the stretch. The stretch is the
        # drag handle: a bare widget ignores a press, so it reaches the dock
        # underneath and the panel still tears off.
        self._slot = self.row.count()
        self.row.addStretch(1)
        self.close_btn = QToolButton(self)
        self.close_btn.setText("✕")
        self.close_btn.setToolTip("Close this panel")
        self.row.addWidget(self.close_btn)
        if dock is not None:
            self.close_btn.clicked.connect(dock.close)
            dock.featuresChanged.connect(self._show_buttons)
            dock.topLevelChanged.connect(self._show_buttons)
        self._show_buttons()
        self.setMinimumHeight(26)

    def sizeHint(self):
        """At least the height the bar asks for. The dock starts its
        content where this hint ends, so a hint shorter than the bar ran
        the panel 5 px under it."""
        return super().sizeHint().expandedTo(self.minimumSize())

    def add_widget(self, widget, *args):
        """Put a widget after the name, before the stretch."""
        self.row.insertWidget(self._slot, widget, *args)
        self._slot += 1

    def close_only_when_floating(self):
        """Show the close button only while the panel is torn off; docked,
        it stays part of the window."""
        self._close_when_floating = True
        self._show_buttons()

    def _show_buttons(self, *_args):
        dock = self._dock
        feats = (dock.features() if dock is not None
                 else QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        closable = bool(feats & QDockWidget.DockWidgetFeature.DockWidgetClosable)
        if self._close_when_floating:
            closable = closable and dock is not None and dock.isFloating()
        self.close_btn.setVisible(closable)

    def mouseDoubleClickEvent(self, ev):
        """A double-click on a dock's title floats it, as Qt's own does."""
        if self._dock is not None and (
                self._dock.features()
                & QDockWidget.DockWidgetFeature.DockWidgetFloatable):
            self._dock.setFloating(not self._dock.isFloating())
        ev.accept()


class _PageTabs(QTabBar):
    """Tabs that always all show: too narrow for every name, each is its
    icon and only the one on show keeps its name. Qt's own answer, arrows
    to scroll by, hid the rest."""

    _PADDING = 8                        # as _QSS has it

    def __init__(self, pages):
        super().__init__()
        self.compact = False
        self._icons = [QIcon(icon) for icon, _title in pages]
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setIconSize(QSize(16, 16))
        for _icon, title in pages:
            self.addTab(title)

    def fit(self, width: int):
        """Show the names if they fit in `width`, else the icons."""
        names = sum(self._name_width(i) for i in range(self.count())
                    if self.isTabVisible(i))
        compact = names > width
        if compact == self.compact:
            return
        self.compact = compact
        for i, icon in enumerate(self._icons):
            # setting one lays the tabs out anew
            self.setTabIcon(i, icon if compact else QIcon())
            self.setTabToolTip(i, self.tabText(i) if compact else "")
        self.updateGeometry()

    def _name_width(self, index) -> int:
        return (self.fontMetrics().horizontalAdvance(self.tabText(index))
                + 2 * self._PADDING + 2)

    def tabSizeHint(self, index):
        size = super().tabSizeHint(index)
        width = self._name_width(index)
        if self.compact:
            icon = self.iconSize().width()
            width = (width + icon + 6 if index == self.currentIndex()
                     else icon + 2 * self._PADDING)
        return QSize(width, size.height())

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if self.compact and index != self.currentIndex():
            option.text = ""


class TabbedTitleBar(DockTitleBar):
    """A title for a dock holding more than one panel, each a tab in the
    bar: Layers and Sheets share a dock, the way the mockup has them, so
    the column keeps the room Properties needs. `pages` is a list of
    (icon, title) for the stack's pages, in order; the icon at the left is
    the page on show."""

    def __init__(self, pages, stack, dock=None):
        super().__init__(pages[0][0], pages[0][1], dock)
        self._pages = pages
        self._stack = stack
        self.title.hide()
        self.tabs = _PageTabs(pages)
        self.tabs.currentChanged.connect(self._show_page)
        self.add_widget(self.tabs)

    def _show_page(self, index: int):
        if 0 <= index < len(self._pages):
            self._stack.setCurrentIndex(index)
            self.icon.setPixmap(self._pages[index][0])
            self._fit()

    def show_tab(self, index: int, shown: bool):
        self.tabs.setTabVisible(index, shown)
        self.tabs.updateGeometry()          # Qt leaves the bar as wide as it was
        self._fit()

    def _fit(self):
        margins = self.row.contentsMargins()
        room = self.width() - margins.left() - margins.right()
        if not self.close_btn.isHidden():
            room -= self.close_btn.sizeHint().width() + self.row.spacing()
        self.tabs.fit(room - self.icon.sizeHint().width()
                      - 2 * self.row.spacing())
        # the tab on show has its icon itself then
        self.icon.setVisible(not self.tabs.compact)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit()

    def show_page(self, index: int):
        self.tabs.setCurrentIndex(index)
