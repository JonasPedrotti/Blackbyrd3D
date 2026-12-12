"""Telling on launch that a newer release is out, with a way to fetch it."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy

from .card_dialog import CardDialog

# the most features the popup lists before "and N more"
_LISTED = 5


def more_text(left: int) -> str:
    return f"and {left} more"


def fit_highlights(words: list[str], fits) -> tuple[list[str], int]:
    """(the most leading words `fits` takes, how many are left over).
    `fits(shown, left)` says whether that many words, and "and N more"
    after them when any are left, find room."""
    for count in range(len(words), 0, -1):
        if fits(words[:count], len(words) - count):
            return words[:count], len(words) - count
    return [], len(words)


class UpdatePrompt(CardDialog):
    """Not modal, it blocks nothing. Only shown without the welcome screen,
    which takes the news as a band instead."""

    downloadRequested = Signal()

    def __init__(self, parent):
        super().__init__(parent, "", title="Update available")
        self.setWindowModality(Qt.WindowModality.NonModal)
        card = self.card
        col = self.column
        self.heading.setMinimumWidth(340)
        self.body = QLabel(card)
        self.body.setObjectName("body")
        self.body.setWordWrap(True)
        col.addWidget(self.body)
        self.features = QLabel(card)
        self.features.setObjectName("body")
        self.features.setWordWrap(True)
        self.features.setTextFormat(Qt.TextFormat.RichText)
        self.features.hide()
        col.addWidget(self.features)
        col.addSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.download = QPushButton("Download now", card)
        self.download.setObjectName("primaryButton")
        self.download.setDefault(True)
        self.cancel = QPushButton("Cancel", card)
        for b in (self.download, self.cancel):
            b.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
            row.addWidget(b, 1)
        col.addLayout(row)

        self.download.clicked.connect(self.downloadRequested)
        self.download.clicked.connect(self.accept)
        self.cancel.clicked.connect(self.reject)

    def set_release(self, version: str, current: str,
                    installs: bool = False,
                    highlights: list[str] | None = None):
        self.heading.setText(f"Blackbyrd3D {version} is available")
        if installs:
            self.download.setText("Update now")
            self.body.setText(f"You have version {current}. Blackbyrd3D "
                              "downloads and installs it, then restarts.")
        else:
            self.download.setText("Download now")
            self.body.setText(f"You have version {current}.")
        self._show_features(highlights or [])

    def _show_features(self, words: list[str]):
        """The new release's features, the first few and how many more."""
        import html
        shown, left = fit_highlights(
            words, lambda shown, _left: len(shown) <= _LISTED)
        if not shown:
            self.features.hide()
            return
        lines = [f"• {html.escape(w)}" for w in shown]
        if left:
            lines.append(f"<i>{more_text(left)}</i>")
        self.features.setText("New in it:<br>" + "<br>".join(lines))
        self.features.show()
