"""Transforming what is picked on a sheet goes through the prompts the model
does: the same live preview, and scale1d picks along its axis once the
reference point is set."""

from __future__ import annotations

import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import DetailView, Layout


@pytest.fixture
def sheet():
    w = MainWindow()
    w.resize(1200, 800)
    w.scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    lay = Layout(name="Sheet1")
    det = DetailView(x=20.0, y=20.0, w=100.0, h=60.0)
    lay.details.append(det)
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    w.viewport.layout_view.selected = [("detail", det)]
    yield w, det
    w.mark_saved()
    w.close()


def _request(w):
    return w.processor.request


@pytest.mark.parametrize("command", ["move", "scale", "scale1d", "rotate",
                                     "mirror"])
def test_a_picked_detail_is_previewed(sheet, command):
    w, _det = sheet
    w.run_command(command)
    w.processor.provide_text("20,20,0")
    if command in ("scale", "scale1d", "rotate"):
        w.processor.provide_text("120,20,0")
    req = _request(w)
    assert req.preview_fn is not None
    assert req.preview_fn((60.0, 50.0, 0.0)) is not None


def test_scale1d_picks_along_its_axis(sheet):
    w, det = sheet
    w.run_command("scale1d")
    w.processor.provide_text("20,20,0")
    w.processor.provide_text("120,20,0")
    req = _request(w)
    base, axis = req.axis_lock
    assert tuple(base)[:2] == (20.0, 20.0)
    assert tuple(axis)[:2] == (100.0, 0.0)
    w.processor.provide_text("220,20,0")
    assert (det.x, det.w, det.h) == pytest.approx((20.0, 200.0, 60.0))


def test_a_sheet_picks_with_the_model_s_crosshair(sheet):
    w, _det = sheet
    vp = w.viewport
    w.run_command("move")
    assert vp.point_mode
    assert vp._cursor_shape == "drawn"
