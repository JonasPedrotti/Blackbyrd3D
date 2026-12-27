"""Python's cycle collector freed widgets while Qt was working on them, or
from a background thread, and the heap broke. In the app it now runs from a
timer in the event loop only."""

import gc
import threading
import weakref

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from blackbyrd3d.utils import memory


class _Loop:
    """Garbage only the collector can clear."""

    def __init__(self):
        self.me = self


def _a_lot():
    return [[] for _ in range(gc.get_threshold()[0] + 100)]


@pytest.fixture
def sweeper():
    gc.enable()
    timer = memory.sweep_between_events(QApplication.instance())
    yield timer
    timer.stop()
    timer.deleteLater()


def test_nothing_is_collected_outside_the_event_loop(sweeper):
    gone = weakref.ref(_Loop())
    kept = _a_lot()
    worker = threading.Thread(target=_a_lot)
    worker.start()
    worker.join()
    assert not gc.isenabled()
    assert gone() is not None
    del kept


def test_the_event_loop_clears_it(sweeper):
    sweeper.setInterval(10)
    gone = weakref.ref(_Loop())
    kept = _a_lot()
    QTest.qWait(100)
    assert gone() is None
    assert not gc.isenabled()
    del kept


def test_a_sweep_works_with_used_lists_lying_ready():
    gone = weakref.ref(_Loop())
    kept = _a_lot()
    spare = [[] for _ in range(200)]
    del spare                   # Python hands these out again first
    memory.sweep()
    assert gone() is None
    del kept


def test_little_made_means_no_pass():
    gc.collect()
    passes = sum(g["collections"] for g in gc.get_stats())
    memory.sweep()
    assert sum(g["collections"] for g in gc.get_stats()) == passes


def test_a_dropped_window_outlives_its_polishing(sweeper):
    seen = []

    class Panel(QWidget):
        def __init__(self):
            super().__init__()
            self.me = self

        def event(self, ev):
            if ev.type() == QEvent.Type.Polish:
                _a_lot()
                seen.append(True)
            return super().event(ev)

    gone = weakref.ref(Panel())
    gone().ensurePolished()
    assert seen and gone() is not None
