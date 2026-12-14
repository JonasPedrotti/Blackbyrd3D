"""Inside a detail, `detailmove` takes a point in the model and then a
point on the sheet, a corner of the detail's frame say, and slides what
the detail shows so the one lies exactly on the other. The frame, the
scale and the direction stay; one undo puts it back."""

from __future__ import annotations

import pytest

from blackbyrd3d.core.layout import DetailView, Layout, detail_project
from blackbyrd3d.ui.camera import STANDARD_VIEWS
from tests.test_a_detail_can_hide_objects_of_its_own import _inside


def _sheet(scene, view="top", **extra):
    az, el = STANDARD_VIEWS[view]
    det = DetailView(x=20, y=40, w=180, h=150, azimuth=az, elevation=el,
                     target=[694259.28, 5187549.43, 401.6],
                     scale_denom=500.0, display_mode="hidden", **extra)
    lay = Layout(name="Sheet")
    lay.details.append(det)
    scene.layouts.append(lay)
    return det


@pytest.mark.parametrize("view", ["top", "front", "right"])
def test_the_model_point_lands_on_the_frame_corner(env, view):
    scene, sel, hist, ctx, proc = env
    det = _sheet(scene, view)
    _inside(ctx, det)
    frame = (det.x, det.y, det.w, det.h, det.scale_denom)
    proc.run("detailmove")
    point = (694300.0, 5187500.0, 401.6)
    proc.provide(point)
    assert ctx.paper_points
    proc.provide((20.0, 40.0, 0.0))
    assert proc.active is None
    assert detail_project(det, point) == pytest.approx((20.0, 40.0),
                                                       abs=1e-9)
    assert (det.x, det.y, det.w, det.h, det.scale_denom) == frame


def test_one_undo_puts_it_back(env):
    scene, sel, hist, ctx, proc = env
    det = _sheet(scene)
    before = list(det.target)
    _inside(ctx, det)
    proc.run("detailmove")
    proc.provide((694300.0, 5187500.0, 0.0))
    proc.provide((20.0, 40.0, 0.0))
    assert det.target != before
    hist.undo()
    det = scene.layouts[0].details[0]
    assert det.target == pytest.approx(before)


def test_a_locked_detail_keeps_its_view(env):
    scene, sel, hist, ctx, proc = env
    det = _sheet(scene, locked=True)
    before = list(det.target)
    _inside(ctx, det)
    proc.run("detailmove")
    assert proc.active is None
    assert det.target == before


def test_with_no_detail_picked_it_says_what_to_do(env):
    from tests.conftest import StubViewport
    scene, sel, hist, ctx, proc = env
    _sheet(scene)
    ctx.viewport = StubViewport("sheet")
    said = []
    ctx.echo = said.append
    proc.run("detailmove")
    assert proc.active is None
    assert any("Pick one detail" in line for line in said)


class _Signal:
    def emit(self, *args):
        pass


def _picked_on_the_sheet(ctx, detail):
    """A sheet with `detail` picked on it and nothing entered."""
    from tests.conftest import StubViewport

    pane = StubViewport("sheet")
    pane.update = lambda: None
    pane.layoutSelectionChanged = _Signal()
    lv = pane.layout_view
    lv.vp = pane
    lv.selected = [("detail", detail)]
    lv._entered = lambda: (detail if lv.entered_detail == detail.id
                           else None)

    def go_into(d):
        lv.entered_detail, lv.selected = d.id, []

    def come_out():
        lv.entered_detail = None

    lv._go_into, lv._come_out = go_into, come_out
    ctx.viewport = pane
    return lv


def test_a_detail_only_picked_moves_too_and_stays_picked(env):
    scene, sel, hist, ctx, proc = env
    det = _sheet(scene)
    lv = _picked_on_the_sheet(ctx, det)
    proc.run("detailmove")
    assert lv.entered_detail == det.id
    point = (694300.0, 5187500.0, 401.6)
    proc.provide(point)
    proc.provide((200.0, 190.0, 0.0))
    assert proc.active is None
    assert detail_project(det, point) == pytest.approx((200.0, 190.0),
                                                       abs=1e-9)
    assert lv.entered_detail is None
    assert lv.selected == [("detail", det)]


def test_cancelling_a_picked_detail_comes_back_out(env):
    scene, sel, hist, ctx, proc = env
    det = _sheet(scene)
    before = list(det.target)
    lv = _picked_on_the_sheet(ctx, det)
    proc.run("detailmove")
    proc.cancel()
    assert lv.entered_detail is None
    assert lv.selected == [("detail", det)]
    assert det.target == before
