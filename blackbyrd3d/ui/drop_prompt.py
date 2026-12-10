"""Asking what a drawing dropped on the window is for: opened as the
document, or its objects added to the one open."""

from __future__ import annotations

import os

from PySide6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QPushButton, QRadioButton, QSizePolicy,
)

from .card_dialog import CardDialog

OPEN, IMPORT = "open", "import"


class DropPrompt(CardDialog):
    def __init__(self, parent, path: str):
        super().__init__(parent, os.path.basename(path), title="Dropped file")
        card, col = self.card, self.column
        self.heading.setMinimumWidth(180)
        col.addSpacing(4)

        self._group = QButtonGroup(self)
        self._choices = {}
        for key, label in ((OPEN, "Open file"), (IMPORT, "Import file")):
            button = QRadioButton(label, card)
            self._group.addButton(button)
            self._choices[key] = button
            col.addWidget(button)
        self._choices[OPEN].setChecked(True)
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
        return OPEN if self._choices[OPEN].isChecked() else IMPORT


def ask_drop(parent, path: str) -> str | None:
    """OPEN or IMPORT; None when Cancel, the cross or Escape was chosen."""
    prompt = DropPrompt(parent, path)
    if prompt.exec() != DropPrompt.DialogCode.Accepted:
        return None
    return prompt.choice()
