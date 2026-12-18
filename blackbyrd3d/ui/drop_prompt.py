"""Asking what a file dropped on the window is for: opened as the
document, its objects added to the one open, or attached by link."""

from __future__ import annotations

import os

from PySide6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QPushButton, QRadioButton, QSizePolicy,
)

from .card_dialog import CardDialog

OPEN, IMPORT, ATTACH = "open", "import", "attach"
_LABELS = {OPEN: "Open file", IMPORT: "Import file", ATTACH: "Attach file"}


class DropPrompt(CardDialog):
    def __init__(self, parent, path: str,
                 choices=(OPEN, IMPORT, ATTACH), default=OPEN):
        super().__init__(parent, os.path.basename(path), title="Dropped file")
        card, col = self.card, self.column
        self.heading.setMinimumWidth(180)
        col.addSpacing(4)

        self._group = QButtonGroup(self)
        self._choices = {}
        for key in choices:
            button = QRadioButton(_LABELS[key], card)
            self._group.addButton(button)
            self._choices[key] = button
            col.addWidget(button)
        self._choices[default].setChecked(True)
        col.addSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(8)
        cancel = QPushButton("Cancel", card)
        ok = QPushButton("OK", card)
        ok.setObjectName("primaryButton")
        for b in (cancel, ok):
            b.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
            row.addWidget(b, 1)
        col.addLayout(row)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        ok.setDefault(True)

    def choice(self) -> str:
        return next(k for k, b in self._choices.items() if b.isChecked())


def ask_drop(parent, path: str, choices=(OPEN, IMPORT, ATTACH),
             default=OPEN) -> str | None:
    """One of `choices`; None when Cancel, the cross or Escape was chosen."""
    prompt = DropPrompt(parent, path, choices, default)
    if prompt.exec() != DropPrompt.DialogCode.Accepted:
        return None
    return prompt.choice()
