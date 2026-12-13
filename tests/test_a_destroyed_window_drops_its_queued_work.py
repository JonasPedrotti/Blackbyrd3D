"""Work a panel queued for the next turn of the event loop is dropped when
its window is destroyed first.

A rebuild queued without a receiver ran on a tree that was already gone,
and the RuntimeError landed in whichever test happened to run next.
"""

from __future__ import annotations

import sys

import shiboken6
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.ui.layers_panel import LayersPanel
from blackbyrd3d.ui.structure_panel import StructurePanel


def test_queued_panel_rebuilds_die_with_the_window(monkeypatch):
    errors = []
    monkeypatch.setattr(sys, "excepthook",
                        lambda kind, value, tb: errors.append(value))
    w = MainWindow()
    w.findChild(StructurePanel)._editor_closed()
    layers = w.findChild(LayersPanel)
    layers._in_item_change = True
    layers.rebuild()
    shiboken6.delete(w)
    QApplication.processEvents()
    assert errors == []
