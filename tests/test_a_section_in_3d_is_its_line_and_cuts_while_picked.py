"""In a view at a slant a section is its line, with its arrows and name
lying in the model; picked by itself it cuts there, as a clipping plane
does, wherever it is dragged to, and stops when it is let go of."""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.ui import section_mark


@pytest.fixture(scope="module")
def _qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(_qapp):
    w = MainWindow()
    w.resize(1200, 800)
    w.scene.add(g.make_box((0, 0, 0), 10, 6, 4), name="House")
    yield w
    w.mark_saved()
    w.close()


def _section(win, *points, view="top"):
    win.switch_space("model")
    win.viewport.set_view(view)
    before = set(win.scene.objects)
    win.processor.run("sectionview")
    for p in points or ("-2,3,0", "12,3,0", "5,20,0"):
        win.processor.provide_text(p)
    assert not win.processor.busy
    win.switch_space("model")
    win.viewport.set_view("perspective")
    win.viewport.zoom_extents()
    win.selection.clear()
    return next(o for o in win.scene.all() if o.id not in before)


def _clips(win):
    vp = win.viewport
    return vp._clip_vectors(vp.cut_key)


@pytest.mark.parametrize("view", ["perspective", "isometric"])
def test_it_is_a_line_on_the_ground_looking_the_right_way(win, view):
    a = _section(win)
    vp = win.viewport
    vp.set_view(view)
    (plane, start, end, look), = vp._section_lines()
    assert plane is a
    assert sorted([start[0], end[0]]) == pytest.approx([-2, 12])
    assert [start[1], end[1], start[2], end[2]] == pytest.approx([3, 3, 0, 0])
    assert look == pytest.approx((0, 1, 0))
    # the plane itself is not drawn, nor picked through
    assert a.id in vp._put_by_sections()
    assert [t for _p, _o, t, *_ in vp._section_letters(1200, 800)] \
        == ["A", "A"]


def test_a_level_one_is_marked_along_its_side_and_looks_down(win):
    _section(win, "-1,0,2", "11,0,2", "5,0,-9", view="front")
    (_plane, a, b, look), = win.viewport._section_lines()
    assert a[2] == b[2] == pytest.approx(2)
    assert look == pytest.approx((0, 0, -1))


@pytest.mark.parametrize("view", ["top", "front", "right"])
def test_plan_and_elevation_stay_as_they_were(win, view):
    a = _section(win)
    win.viewport.set_view(view)
    win.selection.set([a.id])
    assert win.viewport._section_lines() == []
    assert _clips(win) == []


def test_it_cuts_only_while_it_is_picked_by_itself(win):
    a = _section(win)
    house = next(o for o in win.scene.all() if o.name == "House")
    assert _clips(win) == []
    win.selection.set([a.id])
    clip, = _clips(win)
    assert clip @ (5, 4, 1, 1) > 0 > clip @ (5, 2, 1, 1)
    # a passing look, which the title does not call a cut view
    assert not win.viewport.is_cut()
    win.selection.set([a.id, house.id])
    assert _clips(win) == []
    win.selection.clear()
    assert _clips(win) == []
    assert "perspective" not in a.clip_plane["on_in"]


def test_the_cut_follows_a_drag(win):
    a = _section(win)
    win.selection.set([a.id])
    m = np.eye(4)
    m[1, 3] = 2
    win.selection.live_preview = {a.id: m}
    clip, = _clips(win)
    assert clip @ (5, 5.5, 1, 1) > 0 > clip @ (5, 4.5, 1, 1)
    (_plane, start, _end, _look), = win.viewport._section_lines()
    assert start[1] == pytest.approx(5)
    win.selection.live_preview = None


def test_a_paused_one_does_not_cut(win):
    a = _section(win)
    win.scene.update(a.id, clip_plane={**a.clip_plane, "enabled": False})
    win.selection.set([a.id])
    assert _clips(win) == []


def test_a_click_on_the_line_or_a_band_round_it_picks_it(win):
    a = _section(win)
    vp = win.viewport
    w, h = vp.width(), vp.height()
    spot = vp.camera.project(np.array([[-1.0, 3, 0], [11, 3, 0]]), w, h)
    # the end nearer the eye stands clear of the house
    x, y, _d = spot[int(spot[:, 2].argmin())]
    assert vp.pick_object(float(x), float(y)) == a.id
    assert vp.pick_object(float(x), float(y) + 60) != a.id
    assert a.id in vp._box_pick(x - 5, y - 5, x + 5, y + 5, True)
    assert a.id not in vp._box_pick(x - 5, y - 5, x + 5, y + 5, False)
    win.scene.update(a.id, locked=True)
    assert vp.pick_object(float(x), float(y)) != a.id


def test_the_house_before_the_line_is_picked_first(win):
    _section(win)
    house = next(o for o in win.scene.all() if o.name == "House")
    vp = win.viewport
    x, y, _d = vp.camera.project(np.array([[5.0, 3, 0]]), vp.width(),
                                 vp.height())[0]
    assert vp.pick_object(float(x), float(y)) == house.id


@pytest.mark.parametrize("style", section_mark.STYLES)
def test_the_parts_lie_flat_and_point_where_it_looks(style):
    segs, tris = section_mark.space_parts(
        (0, 3, 0), (10, 3, 0), (0, 1, 0), style, .01, .02)
    points = np.concatenate([segs.reshape(-1, 3), tris.reshape(-1, 3)])
    assert np.isfinite(points).all() and np.allclose(points[:, 2], 0)
    assert points[:, 1].max() > 3.1
    assert points[:, 1].min() > 2.95
