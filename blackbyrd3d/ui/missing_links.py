"""Telling, once a drawing is open, which of its attached files were not
found, with a way to point each one at where it is now."""

from __future__ import annotations

import os

from PySide6.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
)

from . import theme
from .card_dialog import CardDialog


class MissingLinks(CardDialog):
    """`find(bid)` asks for the file and relinks to it, answering whether
    it did."""

    def __init__(self, parent, unresolved: dict, find):
        n = len(unresolved)
        super().__init__(parent, "Attached file not found" if n == 1
                         else f"{n} attached files not found",
                         title="Attached files")
        card, col = self.card, self.column
        intro = QLabel("The drawing shows nothing of "
                       + ("this file" if n == 1 else "these files")
                       + " until you relink "
                       + ("it" if n == 1 else "them") + ".", card)
        intro.setWordWrap(True)
        col.addWidget(intro)
        col.addSpacing(6)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        self._buttons = {}
        for row, (bid, kept) in enumerate(unresolved.items()):
            path = kept["def"]["link"].get("path", "")
            name = QLabel(os.path.basename(path) or kept["def"]["name"], card)
            name.setToolTip(path)
            where = QLabel(os.path.dirname(path), card)
            where.setStyleSheet(f"color: {theme.TEXT_MUTED};")
            where.setToolTip(path)
            button = QPushButton("Relink…", card)
            button.clicked.connect(lambda _=False, b=bid: self._find(b))
            grid.addWidget(name, 2 * row, 0)
            grid.addWidget(where, 2 * row + 1, 0)
            grid.addWidget(button, 2 * row, 1, 2, 1)
            self._buttons[bid] = button
        col.addLayout(grid)
        col.addSpacing(14)

        self._find_file = find
        buttons = QHBoxLayout()
        later = QPushButton("Later", card)
        later.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
        later.clicked.connect(self.reject)
        buttons.addWidget(later)
        col.addLayout(buttons)

    def _find(self, bid):
        if not self._find_file(bid):
            return
        button = self._buttons.pop(bid)
        button.setText("Relinked")
        button.setEnabled(False)
        if not self._buttons:
            self.accept()


def ask(window):
    """The card for the drawing open in `window`, when anything attached to
    it was not found."""
    from .. import fileio
    scene = window.scene
    if not scene.unresolved_links:
        return
    project = getattr(window.ctx, "current_path", None)

    def find(bid):
        kept = scene.unresolved_links.get(bid)
        if kept is None:
            return True
        old = kept["def"]["link"].get("path", "")
        path = window._pick_file(
            save=False, title=f"Find {os.path.basename(old)}",
            filters=fileio.import_filter(),
            directory=os.path.dirname(project) if project else "")
        if not path:
            return False
        window.run_command("relink --headless", kept["def"]["name"], path)
        return bid not in scene.unresolved_links

    MissingLinks(window, dict(scene.unresolved_links), find).exec()
