"""A double-click on a curve showing its points adds a control point."""

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.curve_places import CurvePlaces, add_point
from tests.test_the_gumball_takes_hold_of_a_control_point import (  # noqa: F401
    CTRL, NONE, _click, _near, _points, _screen, pane)

BENT = [(0, 0, 0), (10, 20, 0), (30, -10, 0), (40, 10, 0), (60, 0, 0)]


ALT = Qt.KeyboardModifier.AltModifier


def _hover(vp, x, y, mods=NONE):
    vp.mouseMoveEvent(QMouseEvent(
        QEvent.Type.MouseMove, QPointF(x, y), QPointF(x, y),
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, mods))


def _double(vp, x, y, mods=NONE):
    _click(vp, x, y, mods)
    vp.mouseDoubleClickEvent(QMouseEvent(
        QEvent.Type.MouseButtonDblClick, QPointF(x, y), QPointF(x, y),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, mods))


def test_the_marker_shows_where_and_how_far(pane):
    vp, obj = pane
    vp.snaps.enabled = False
    _hover(vp, *_screen(vp, (3.0, 0.0, 0.0)))
    oid, place, name = vp._add_point
    assert name is None and oid == obj.id and _near(place.point, (3, 0, 0), 1e-3)
    assert place.before == pytest.approx(3, abs=1e-3)
    assert place.after == pytest.approx(7, abs=1e-3)
    vp._update_draw_readout()
    nearer = vp.scene.format_length(place.before)
    assert vp._draw_readout.text() == nearer
    _hover(vp, *_screen(vp, (3.0, 6.0, 0.0)))
    assert vp._add_point is None


def test_a_double_click_adds_the_point_and_leaves_the_selection(pane):
    vp, obj = pane
    vp.snaps.enabled = False
    vp.selection.set([obj.id])
    _double(vp, *_screen(vp, (3.0, 0.0, 0.0)))
    pts = _points(vp, obj)
    assert len(pts) == 5 and _near(pts[1], (3, 0, 0), 1e-3)
    assert vp.selection.ids == [obj.id] and not vp.selection.subobjects


def test_a_held_point_stays_the_one_held(pane):
    vp, obj = pane
    vp.snaps.enabled = False
    vp.selection.toggle_subobject(obj.id, "cv", 3)
    _click(vp, *_screen(vp, (3.0, 0.0, 0.0)), ALT)
    assert vp.selection.subobjects == [(obj.id, "cv", 4)]
    assert _near(_points(vp, obj)[4], (20, 10, 0))


def test_it_keeps_to_the_exact_middle(pane):
    vp, obj = pane
    vp.snaps.enabled = True
    x, y = _screen(vp, (5.0, 0.0, 0.0))
    _hover(vp, x + 3, y)
    assert "Mid" in vp._add_point[2]
    vp._update_draw_readout()
    assert vp._draw_readout.text().startswith("Mid")
    _double(vp, x + 3, y)
    assert _near(_points(vp, obj)[1], (5, 0, 0), 1e-9)


def test_the_middle_does_not_pull_with_mid_switched_off(pane):
    vp, _obj = pane
    vp.snaps.enabled = True
    vp.snaps.types["mid"] = False
    x, y = _screen(vp, (5.0, 0.0, 0.0))
    _hover(vp, x + 3, y)
    assert vp._add_point is None or vp._add_point[2] != "Mid"
    assert vp._add_point[1].before != pytest.approx(5, abs=1e-6)


def test_alt_click_adds_one_point_per_click(pane):
    vp, obj = pane
    vp.snaps.enabled = False
    at = _screen(vp, (3.0, 0.0, 0.0))
    _hover(vp, *at, ALT)
    assert vp._add_point is not None
    _click(vp, *at, ALT)
    assert len(_points(vp, obj)) == 5
    _click(vp, *_screen(vp, (5.5, 0.0, 0.0)), ALT)
    pts = _points(vp, obj)
    assert len(pts) == 6 and _near(pts[2], (5.5, 0, 0), 1e-3)


def test_grid_snap_takes_whole_steps_along_the_curve(pane):
    vp, obj = pane
    vp.snaps.enabled = False
    vp.grid_snap, vp.grid_snap_step = True, 1.0
    _double(vp, *_screen(vp, (10.0, 3.2, 0.0)))
    assert _near(_points(vp, obj)[2], (10, 3, 0), 1e-9)


@pytest.mark.parametrize("how", ["points off", "on a point", "ctrl",
                                 "picking a point"])
def test_nothing_is_added_when_it_was_not_meant(pane, how):
    vp, obj = pane
    at, mods = (3.0, 0.0, 0.0), NONE
    if how == "points off":
        vp.cv_enabled.clear()
    elif how == "on a point":
        at = (10.0, 0.0, 0.0)
    elif how == "ctrl":
        mods = CTRL
    else:
        vp.point_mode = True
    _double(vp, *_screen(vp, at), mods)
    assert len(_points(vp, obj)) == 4


def test_a_locked_curve_is_left_alone(pane):
    vp, obj = pane
    obj.locked = True
    _hover(vp, *_screen(vp, (3.0, 0.0, 0.0)))
    assert vp._add_point is None


def test_adding_never_moves_a_smooth_curve():
    curve = g.make_control_curve(BENT, degree=3)
    places = CurvePlaces(curve)
    place = places.middle(0)
    assert place.before == pytest.approx(place.after, abs=1e-6)
    out, index = add_point(curve, place)
    assert len(g.get_control_points(out)) == len(BENT) + 1
    assert g.max_deviation(curve, out) < 1e-6
    old = np.asarray(g.get_control_points(curve))
    new = np.asarray(g.get_control_points(out))[index]
    assert np.linalg.norm(old - new, axis=1).min() > 1e-3


def test_no_second_point_on_top_of_the_first():
    curve = g.make_control_curve(BENT, degree=3)
    place = CurvePlaces(curve).middle(0)
    out, _index = add_point(curve, place)
    again = CurvePlaces(out)
    assert again.place(*again.on(place.point)) is None


@pytest.mark.parametrize("shape", [
    g.make_circle((0, 0, 0), 10), g.make_line((0, 0, 0), (10, 0, 0)),
    g.make_polyline([(0, 0, 0), (10, 0, 0), (10, 10, 0)], closed=True)])
def test_circles_lines_and_loops_take_a_point_too(shape):
    out, _index = add_point(shape, CurvePlaces(shape).middle(0))
    assert len(g.get_control_points(out)) == len(g.get_control_points(shape)) + 1
    assert g.is_closed_curve(out) == g.is_closed_curve(shape)
    assert g.max_deviation(shape, out) < 1e-6
