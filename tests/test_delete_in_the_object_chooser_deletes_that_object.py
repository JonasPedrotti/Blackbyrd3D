"""Delete in the object chooser deletes the lit row's object.

With several objects under the cursor the chooser lists them, and the one
you are after is often the one you want gone. Delete or Backspace on a row
now takes that object out and shuts the list, instead of first choosing it
and then pressing Delete again.
"""

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import geometry as g


@pytest.fixture
def window():
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.resize(1200, 800)
    w.show()
    QApplication.processEvents()
    yield w
    w.mark_saved()
    w.close()
    w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _stack(scene, count: int):
    return [scene.add(g.make_box((-3, -3, i * 10.0), 6, 6, 6))
            for i in range(count)]


def _open_chooser(vp):
    from PySide6.QtCore import QPointF
    vp._press_pos = QPointF(vp.width() / 2, vp.height() / 2)
    vp._hold_mods = Qt.KeyboardModifier.NoModifier
    vp._offer_the_stack()
    assert vp._chooser is not None
    return vp._chooser


@pytest.mark.parametrize("key", [Qt.Key.Key_Delete, Qt.Key.Key_Backspace])
def test_delete_on_a_row_deletes_that_object_and_closes(window, key):
    vp = window.viewport
    vp.set_view("top")
    boxes = _stack(window.scene, 3)
    other = window.scene.add(g.make_box((50, 50, 0), 2, 2, 2))
    window.selection.set([other.id])
    QApplication.processEvents()
    menu = _open_chooser(vp)
    second = list(menu._widgets)[1]
    menu.setActiveAction(second)

    QTest.keyClick(menu, key)
    QApplication.processEvents()

    assert window.scene.get(second.data()) is None
    assert sum(window.scene.get(b.id) is not None for b in boxes) == 2
    assert window.scene.get(other.id) is not None, "the earlier pick went too"
    assert vp._chooser is None and not menu.isVisible()


def test_delete_in_the_chooser_can_be_undone(window):
    vp = window.viewport
    vp.set_view("top")
    _stack(window.scene, 2)
    QApplication.processEvents()
    menu = _open_chooser(vp)
    gone = list(menu._widgets)[0].data()

    QTest.keyClick(menu, Qt.Key.Key_Delete)
    QApplication.processEvents()
    assert window.scene.get(gone) is None

    window.run_command("undo")
    QApplication.processEvents()
    assert window.scene.get(gone) is not None
