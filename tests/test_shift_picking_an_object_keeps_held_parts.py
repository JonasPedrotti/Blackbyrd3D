"""Shift or Ctrl picking whole objects leaves the faces, edges and corners
held on other objects held, so both can be moved together. A plain pick
still starts afresh, and the object picked whole lets go of its own parts."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g

SHIFT = Qt.KeyboardModifier.ShiftModifier
CTRL = Qt.KeyboardModifier.ControlModifier
NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    win = MainWindow()
    win.resize(1200, 800)
    win.show()
    QApplication.processEvents()
    yield win
    win.processor.cancel()
    win.mark_saved()
    win.close()
    QApplication.processEvents()


def _held(win):
    a = win.scene.add(g.make_box((0, 0, 0), 2, 2, 2), name="A")
    b = win.scene.add(g.make_box((5, 0, 0), 2, 2, 2), name="B")
    c = win.scene.add(g.make_box((10, 0, 0), 2, 2, 2), name="C")
    sel = win.selection
    sel.toggle_subobject(a.id, "face", 0)
    sel.toggle_subobject(b.id, "edge", 1)
    return a, b, c


def test_shift_click_keeps_parts_held_on_other_objects(win):
    a, b, c = _held(win)
    win._on_object_clicked(c.id, SHIFT, win.viewport)
    assert win.selection.ids == [c.id]
    assert win.selection.subobjects == [(a.id, "face", 0), (b.id, "edge", 1)]


def test_the_object_picked_whole_lets_go_of_its_parts(win):
    a, b, _c = _held(win)
    win._on_object_clicked(b.id, SHIFT, win.viewport)
    assert win.selection.ids == [b.id]
    assert win.selection.subobjects == [(a.id, "face", 0)]


def test_ctrl_click_takes_a_whole_object_back_and_keeps_parts(win):
    a, b, c = _held(win)
    win._on_object_clicked(c.id, SHIFT, win.viewport)
    win._on_object_clicked(c.id, CTRL, win.viewport)
    assert win.selection.ids == []
    assert win.selection.subobjects == [(a.id, "face", 0), (b.id, "edge", 1)]


def test_shift_band_keeps_parts_held(win):
    a, b, c = _held(win)
    win._on_box_selected([c.id], SHIFT)
    assert win.selection.ids == [c.id]
    assert len(win.selection.subobjects) == 2


def test_a_plain_click_starts_afresh(win):
    _a, _b, c = _held(win)
    win._on_object_clicked(c.id, NONE, win.viewport)
    assert win.selection.ids == [c.id]
    assert win.selection.subobjects == []
