"""What's new: the changelog's points for the versions just installed."""

from __future__ import annotations

import html
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QScrollArea

from . import theme
from .card_dialog import CardDialog

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")


def entry_html(entry: str) -> str:
    """One changelog bullet as rich text: **bold** and `code` kept."""
    text = html.escape(entry, quote=False)
    text = _BOLD.sub(r"<b style='color:#e8e8ea'>\1</b>", text)
    return _CODE.sub(r"<code>\1</code>", text)


def notes_html(notes) -> str:
    parts = []
    for version, entries in notes:
        if len(notes) > 1:
            parts.append(f"<p style='color:{theme.ACCENT}; "
                         f"font-weight:600; margin:10px 0 2px 0'>"
                         f"{html.escape(version)}</p>")
        items = "".join(f"<li style='margin-bottom:6px'>{entry_html(e)}</li>"
                        for e in entries)
        parts.append(f"<ul style='margin:0 0 0 -24px'>{items}</ul>")
    return "".join(parts)


class WhatsNewDialog(CardDialog):
    """Not modal: it waits over the welcome screen and blocks nothing."""

    def __init__(self, parent, notes, current: str):
        super().__init__(parent, f"What's new in Blackbyrd3D {current}",
                         title="What's new")
        self.setWindowModality(Qt.WindowModality.NonModal)
        col = self.column
        self.heading.setMinimumWidth(420)

        self.body = QLabel(self.card)
        self.body.setObjectName("body")
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setText(notes_html(notes))
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop)

        scroll = QScrollArea(self.card)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget"
                             " { background: transparent; }")
        scroll.setWidget(self.body)
        scroll.setMinimumWidth(460)
        # short notes take the room they need, long ones scroll
        self.body.adjustSize()
        scroll.setFixedHeight(min(self.body.heightForWidth(440) + 12, 420))
        col.addSpacing(12)
        col.addWidget(scroll)
        col.addSpacing(10)

        self.ok = QPushButton("Got it", self.card)
        self.ok.setObjectName("primaryButton")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        col.addWidget(self.ok, 0, Qt.AlignmentFlag.AlignRight)
