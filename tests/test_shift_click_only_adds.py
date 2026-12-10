"""Shift and a click only ever add to the selection, Ctrl and a click take
out. Shift on something already selected reaches through it for the
nearest object behind that is not."""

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


def _boxes(win):
    return [win.scene.add(g.make_box((x, 0, 0), 2, 2, 2), name=n)
            for x, n in ((0, "A"), (5, "B"), (10, "C"))]


def test_shift_click_on_a_selected_object_keeps_it(win):
    a, b, _c = _boxes(win)
    win._on_object_clicked(a.id, NONE, win.viewport)
    win._on_object_clicked(b.id, SHIFT, win.viewport)
    win._on_object_clicked(a.id, SHIFT, win.viewport)
    assert win.selection.ids == [a.id, b.id]


def test_ctrl_click_takes_a_selected_object_out(win):
    a, b, _c = _boxes(win)
    win._on_object_clicked(a.id, NONE, win.viewport)
    win._on_object_clicked(b.id, SHIFT, win.viewport)
    win._on_object_clicked(a.id, CTRL, win.viewport)
    assert win.selection.ids == [b.id]


def test_ctrl_click_on_an_unselected_object_adds_nothing(win):
    a, b, _c = _boxes(win)
    win._on_object_clicked(a.id, NONE, win.viewport)
    win._on_object_clicked(b.id, CTRL, win.viewport)
    assert win.selection.ids == [a.id]


# --- reaching behind, in a bare viewport ------------------------------------

@pytest.fixture
def view():
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.core.selection import SelectionManager
    from blackbyrd3d.ui import viewport as vp_mod
    scene = Scene()
    v = vp_mod.Viewport(scene, SelectionManager(scene))
    v.resize(800, 600)
    v.set_view("top")
    # in a parallel top view a stack counts as one place and always asks
    v.camera.projection = "perspective"
    yield v
    if v._chooser is not None:
        v._chooser.close()


def _stack(scene, count):
    """Boxes one above another, the highest nearest from the top view."""
    return [scene.add(g.make_box((-3, -3, i * 10.0), 6, 6, 6),
                      name=f"Box {i}")
            for i in range(count)][::-1]


def _click(view, mods):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    picked = []
    view.objectClicked.connect(lambda oid, _m: picked.append(oid))
    # the gumball of the selection sits right where the click lands
    view._live_gumball().hit_test = lambda _x, _y: None
    at = QPointF(view.width() / 2, view.height() / 2)
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        held = (Qt.MouseButton.LeftButton
                if kind == QEvent.Type.MouseButtonPress
                else Qt.MouseButton.NoButton)
        ev = QMouseEvent(kind, at, at, Qt.MouseButton.LeftButton, held, mods)
        if kind == QEvent.Type.MouseButtonPress:
            view.mousePressEvent(ev)
        else:
            view.mouseReleaseEvent(ev)
    return picked


def test_shift_on_a_selected_object_takes_the_one_behind(view):
    front, back = _stack(view.scene, 2)
    view.selection.set([front.id])
    assert _click(view, SHIFT) == [back.id]
    assert view._chooser is None


def test_shift_with_several_behind_offers_the_ones_not_selected(view):
    front, middle, back = _stack(view.scene, 3)
    view.selection.set([front.id])
    assert _click(view, SHIFT) == []
    assert view._chooser is not None
    assert len(view._chooser._widgets) == 2


def test_shift_on_an_unselected_object_takes_it(view):
    front, back = _stack(view.scene, 2)
    view.selection.set([back.id])
    assert _click(view, SHIFT) == [front.id]


def test_a_plain_or_ctrl_click_takes_the_front_one(view):
    front, _back = _stack(view.scene, 2)
    view.selection.set([front.id])
    assert _click(view, NONE) == [front.id]
    assert _click(view, CTRL)[-1] == front.id
