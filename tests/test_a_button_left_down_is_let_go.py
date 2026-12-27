"""A test that ends in the middle of a drag leaves no button down for the
next one, where every mouse move would be a drag (see conftest)."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget


class _Pad(QWidget):
    held = None

    def mouseMoveEvent(self, ev):
        self.held = ev.buttons()


@pytest.mark.parametrize("button", (
    Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton,
    Qt.MouseButton.MiddleButton))
def test_each_starts_with_the_mouse_let_go(button):
    QApplication.instance() or QApplication([])
    pad = _Pad()
    pad.setMouseTracking(True)      # told of moves with nothing held too
    pad.show()
    for at in (5, 9):               # a move to where it is, is none
        QTest.mouseMove(pad, QPoint(at, at))
    assert pad.held == Qt.MouseButton.NoButton
    QTest.mousePress(pad, button)           # and left down
