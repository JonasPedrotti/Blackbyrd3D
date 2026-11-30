"""A detail entered with a double-click is left the same way, or with
Escape. Escape gives up one thing at a time: what is picked inside the
detail first, then the detail itself; a command waiting is cancelled
before either."""

from __future__ import annotations

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import DetailView, Layout
from blackbyrd3d.ui.camera import STANDARD_VIEWS


@pytest.fixture
def window(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.resize(1200, 800)
    w.viewport.resize(900, 700)
    box = w.scene.add(g.make_box((0, 0, 0), 10, 10, 10), name="Box")
    az, el = STANDARD_VIEWS["top"]
    detail = DetailView(x=20, y=40, w=180, h=150, azimuth=az, elevation=el,
                        target=[5.0, 5.0, 0.0], scale_denom=1.0)
    lay = Layout(name="Sheet")
    lay.details.append(detail)
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    yield w, box, detail
    w.mark_saved()
    w.close()


def _inside(w, detail):
    lv = w.viewport.layout_view
    return lv.paper_to_screen(detail.x + detail.w / 2,
                              detail.y + detail.h / 2)


def test_a_second_double_click_in_the_detail_leaves_it(window):
    w, _box, detail = window
    lv = w.viewport.layout_view
    lv.double_click(*_inside(w, detail))
    assert lv.entered_detail == detail.id
    lv.double_click(*_inside(w, detail))
    assert lv.entered_detail is None


def test_escape_leaves_the_detail(window):
    w, _box, detail = window
    lv = w.viewport.layout_view
    lv.double_click(*_inside(w, detail))
    w._cancel()
    assert lv.entered_detail is None


def test_escape_first_lets_go_of_what_was_picked_inside(window):
    w, box, detail = window
    lv = w.viewport.layout_view
    lv.double_click(*_inside(w, detail))
    w.selection.set([box.id])
    w._cancel()
    assert not w.selection.ids and lv.entered_detail == detail.id
    w._cancel()
    assert lv.entered_detail is None
