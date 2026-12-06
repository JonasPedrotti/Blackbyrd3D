"""The small card a right-click on the tool strip opens: one box per
category, ticked while its tools are on the strip."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import QCheckBox, QPushButton

from .card_dialog import CardDialog
from .icons import command_icon

_STYLE = """
QCheckBox { color: #c4c5c9; spacing: 8px; padding: 2px 0; }
"""


class ToolbarCategories(CardDialog):
    """`categories` is [(key, title, first command)]; `shown(key)` says
    whether a category is on the strip and `set_shown(key, on)` changes it."""

    def __init__(self, parent, categories, shown, set_shown, at: QPoint | None = None):
        super().__init__(parent, "Toolbar")
        self.setStyleSheet(self.styleSheet() + _STYLE)
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._at = at
        self.boxes: dict[str, QCheckBox] = {}
        self.column.addSpacing(4)
        for key, title, command in categories:
            box = QCheckBox(title)
            box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            icon = command_icon(command)
            if icon is not None:
                box.setIcon(icon)
                box.setIconSize(QSize(18, 18))
            box.setChecked(shown(key))
            box.toggled.connect(lambda on, k=key: set_shown(k, bool(on)))
            self.column.addWidget(box)
            self.boxes[key] = box
        self.column.addSpacing(8)
        done = QPushButton("Done")
        done.setObjectName("primaryButton")
        done.setDefault(True)
        done.clicked.connect(self.accept)
        self.column.addWidget(done, 0, Qt.AlignmentFlag.AlignRight)

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._at is not None:
            # beside the strip, where the click was, kept on its screen
            g = self.frameGeometry()
            g.moveTopLeft(self._at)
            screen = self.screen().availableGeometry()
            g.moveLeft(max(screen.left(), min(g.left(), screen.right() - g.width())))
            g.moveTop(max(screen.top(), min(g.top(), screen.bottom() - g.height())))
            self.move(g.topLeft())
