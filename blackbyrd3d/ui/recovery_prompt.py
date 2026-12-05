"""Asking whether to restore work a session left behind."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy

from .card_dialog import CardDialog

RESTORE, DISCARD, LATER = "restore", "discard", "later"


class RecoveryPrompt(CardDialog):
    def __init__(self, parent, heading: str, body: str):
        super().__init__(parent, heading, title="Recover unsaved work")
        self.answer = LATER
        card, col = self.card, self.column
        self.heading.setMinimumWidth(380)
        text = QLabel(body, card)
        text.setObjectName("body")
        text.setWordWrap(True)
        col.addWidget(text)
        col.addSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(8)
        discard = QPushButton("Discard", card)
        restore = QPushButton("Restore", card)
        restore.setObjectName("primaryButton")
        restore.setDefault(True)
        for b in (restore, discard):
            b.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
            row.addWidget(b, 1)
        col.addLayout(row)

        discard.clicked.connect(lambda: self._finish(DISCARD))
        restore.clicked.connect(lambda: self._finish(RESTORE))
        restore.setFocus()

    def _finish(self, answer: str):
        self.answer = answer
        self.accept()


def ask_restore(parent, heading: str, body: str) -> str:
    """RESTORE or DISCARD; LATER when closed with the cross or Escape,
    which keeps the work for the next start."""
    dlg = RecoveryPrompt(parent, heading, body)
    dlg.exec()
    return dlg.answer
