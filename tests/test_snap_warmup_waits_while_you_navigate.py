"""The snaps are prepared while the window is idle, not between two frames
of a pan: one text read from a file is laid out letter by letter the first
time, longer than a frame, and it showed as a jolt in the middle of the
camera's movement."""

import time

import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


@pytest.fixture
def view():
    QApplication.instance() or QApplication([])
    from blackbyrd3d.ui.viewport import Viewport
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(800, 600)
    return vp


def _steps(view, monkeypatch):
    calls = []
    monkeypatch.setattr(view.snaps, "warm_step",
                        lambda *_: calls.append(1) or False)
    return calls


def test_no_preparation_right_after_the_mouse_moved(view, monkeypatch):
    calls = _steps(view, monkeypatch)
    view._input_at = time.monotonic()
    view._warm_snaps()
    assert calls == []
    assert view._snap_warmer.interval() > 0


def test_preparation_goes_on_once_the_mouse_rests(view, monkeypatch):
    from blackbyrd3d.ui import viewport as vp_mod
    calls = _steps(view, monkeypatch)
    view._input_at = time.monotonic() - vp_mod.SNAP_WARM_REST_S - 0.1
    view._warm_snaps()
    assert calls == [1]
    assert view._snap_warmer.interval() == 0
