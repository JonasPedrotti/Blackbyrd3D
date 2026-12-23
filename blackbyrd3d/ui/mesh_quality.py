"""Choosing how fine a mesh export is, with the file each step makes."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
)

from .card_dialog import CardDialog

STEPS = [("draft", "Draft"), ("standard", "Standard"), ("fine", "Fine"),
         ("ultra", "Ultra")]
DEFAULT = "fine"


def file_size_text(size: int) -> str:
    if size < 1024:
        return f"{size} bytes"
    if size < 1024 ** 2:
        return f"{size / 1024:.0f} KB"
    return f"{size / 1024 ** 2:.1f} MB"


class MeshQualityPrompt(CardDialog):
    """`size_of(key)` gives the bytes an export at that quality writes;
    `on_step(key)` hears each step the slider comes to."""

    def __init__(self, parent, size_of, initial: str = DEFAULT, *,
                 fmt: str = "STL", on_step=None):
        super().__init__(parent, f"{fmt} mesh quality")
        self.quality = None
        self._size_of = size_of
        self._on_step = on_step
        self._sizes: dict[str, int | None] = {}
        card, col = self.card, self.column
        self.heading.setMinimumWidth(380)
        col.addSpacing(12)

        self.slider = QSlider(Qt.Orientation.Horizontal, card)
        self.slider.setRange(0, len(STEPS) - 1)
        self.slider.setPageStep(1)
        self.slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.slider.setTickInterval(1)
        self.slider.setStyleSheet("QSlider { background: transparent; }")
        keys = [k for k, _ in STEPS]
        self.slider.setValue(keys.index(initial) if initial in keys
                             else keys.index(DEFAULT))
        col.addWidget(self.slider)

        # six equal columns put the middle names under the 1/3 and 2/3 stops
        scale = QGridLayout()
        scale.setContentsMargins(0, 0, 0, 0)
        last = len(STEPS) - 1
        for i, (_key, name) in enumerate(STEPS):
            lbl = QLabel(name, card)
            lbl.setObjectName("fieldLabel")
            if i == 0:
                scale.addWidget(lbl, 0, 0, Qt.AlignmentFlag.AlignLeft)
            elif i == last:
                scale.addWidget(lbl, 0, 2 * last - 1,
                                Qt.AlignmentFlag.AlignRight)
            else:
                scale.addWidget(lbl, 0, 2 * i - 1, 1, 2,
                                Qt.AlignmentFlag.AlignHCenter)
        for c in range(2 * last):
            scale.setColumnStretch(c, 1)
        col.addLayout(scale)
        col.addSpacing(12)

        self.size = QLabel(card)
        self.size.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.size.setStyleSheet("color: #e8e8ea; font-weight: 600;")
        col.addWidget(self.size)
        col.addSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(8)
        cancel = QPushButton("Cancel", card)
        export = QPushButton("Export", card)
        export.setObjectName("primaryButton")
        export.setDefault(True)
        for b in (cancel, export):
            b.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
            row.addWidget(b, 1)
        col.addLayout(row)

        cancel.clicked.connect(self.reject)
        export.clicked.connect(self._export)
        self.slider.valueChanged.connect(self._show)
        self.slider.setFocus()
        self._show()

    @property
    def key(self) -> str:
        return STEPS[self.slider.value()][0]

    def _show(self):
        key = self.key
        if key in self._sizes:
            self._show_size(key)
        else:
            self.size.setText("Working out the file size…")
        # let the card paint first, meshing a large part takes a moment
        QTimer.singleShot(0, lambda: self._measure(key))

    def _measure(self, key):
        if key != self.key:
            return
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if self._on_step is not None:
                self._on_step(key)
            if key not in self._sizes:
                try:
                    self._sizes[key] = self._size_of(key)
                except Exception:                          # noqa: BLE001
                    self._sizes[key] = None
        finally:
            QGuiApplication.restoreOverrideCursor()
        self._show_size(key)

    def _show_size(self, key):
        size = self._sizes[key]
        self.size.setText("File size unknown" if size is None
                          else f"File size: {file_size_text(size)}")

    def _export(self):
        self.quality = self.key
        self.accept()
