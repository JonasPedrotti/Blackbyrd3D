"""A curve command on a sheet draws on the paper, over a detail too: only a
detail double-clicked into beforehand draws in the model. A click never
steps into the detail by itself."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import blackbyrd3d.commands  # registers all commands  # noqa: F401
from blackbyrd3d.app import MainWindow
from blackbyrd3d.core.layout import DetailView, Layout


@pytest.fixture
def sheet(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    w = MainWindow()
    w.resize(1200, 800)
    lay = Layout(name="Sheet1")
    det = DetailView(x=100.0, y=80.0, w=200.0, h=150.0, scale_denom=1.0)
    lay.details.append(det)
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    w.viewport.resize(640, 480)
    lv = w.viewport.layout_view
    lv.fit()
    lv._fitted_for = lay.id
    w.viewport.snaps.enabled = False
    yield w, lv, lay
    w.mark_saved()
    w.close()


def _click(vp, lv, x, y):
    sx, sy = lv.paper_to_screen(x, y)
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier,
                     QPoint(round(sx), round(sy)))
    QApplication.processEvents()


def test_a_line_drawn_over_a_detail_lands_on_the_sheet(sheet):
    w, lv, lay = sheet
    w.run_command("line")
    _click(w.viewport, lv, 150.0, 120.0)
    _click(w.viewport, lv, 250.0, 180.0)
    assert lv.entered_detail is None
    assert not w.processor.busy
    assert len(lay.objects) == 1
    assert w.scene.all() == []
