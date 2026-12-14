"""The opening card sits over the middle of the main window, even when the
window is still settling after the card came up, until you drag it away."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QWidget

from blackbyrd3d.ui.progress_card import ProgressCard


@pytest.fixture
def host():
    w = QWidget()
    w.setGeometry(100, 100, 800, 600)
    w.show()
    QApplication.processEvents()
    yield w
    w.close()


def _offset(card, host):
    return (card.frameGeometry().center()
            - host.frameGeometry().center()).manhattanLength()


def test_the_card_follows_a_window_that_moves_after_it_came_up(host):
    card = ProgressCard(host, "Opening plan.byrd", delay=0.0)
    card.setValue(10)
    assert _offset(card, host) <= 2
    host.setGeometry(300, 200, 1000, 700)
    QApplication.processEvents()
    assert _offset(card, host) <= 2
    card.finish()


def test_a_dragged_card_stays_where_it_was_put(host):
    card = ProgressCard(host, "Opening plan.byrd", delay=0.0)
    card.setValue(10)
    card._moved = True
    card.move(card.pos() + QPoint(150, 0))
    where = card.pos()
    host.setGeometry(300, 200, 1000, 700)
    QApplication.processEvents()
    assert card.pos() == where
    card.finish()
