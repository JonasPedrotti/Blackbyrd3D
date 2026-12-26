"""`sectionview` makes a section out of a line in plan: a plane with a view
of its own, looking square at it, that follows it when it moves."""

from __future__ import annotations

import math

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import clipping
from blackbyrd3d.core import geometry as g


@pytest.fixture(scope="module")
def _qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(_qapp):
    w = MainWindow()
    w.scene.add(g.make_box((0, 0, 0), 10, 6, 4), name="House")
    w.active_viewport.set_view("top")
    w.active_viewport.camera.zoom_extents(w.scene.bbox(), 1.5)
    yield w
    w.mark_saved()
    w.close()


def _draw(win, *points):
    win.processor.run("sectionview")
    for p in points:
        win.processor.provide_text(p)
    assert not win.processor.busy
    return clipping.sections_of(win.scene)


def _looks(vp):
    eye = np.asarray(vp.camera.position) - np.asarray(vp.camera.target)
    return -eye / np.linalg.norm(eye)


@pytest.mark.parametrize("side, look", [("5,20,0", (0, 1, 0)),
                                        ("5,-20,0", (0, -1, 0))])
@pytest.mark.parametrize("ends", [("-1,3,0", "11,3,0"), ("11,3,0", "-1,3,0")])
def test_it_opens_looking_toward_the_side_clicked(win, side, look, ends):
    section, = _draw(win, *ends, side)
    vp = win.active_viewport
    assert section.name == "A-A" and vp.section == section.id
    assert _looks(vp) == pytest.approx(look, abs=1e-9)
    assert vp.camera.projection == "parallel"
    # what stands before the plane is cut, what lies beyond it stays
    clip, = vp._clip_vectors(vp.cut_key)
    beyond = np.array([5, 3 + look[1], 1, 1.0])
    before = np.array([5, 3 - look[1], 1, 1.0])
    assert clip @ beyond > 0 > clip @ before
    # and drawing happens in the cut, with the world's heights
    assert vp.cplane.to_world(0, 2)[1:] == pytest.approx((3, 2))


def test_it_cuts_no_other_view(win):
    section, = _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    for view in ("perspective", "top", "front", "a-detail"):
        assert not clipping.cuts_in(section, view)


def test_leaving_goes_back_to_the_view_it_was_opened_from(win):
    vp = win.active_viewport
    before, plane = vp.camera.state(), vp.cplane
    _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    assert vp.view_title() == "A-A"
    assert vp.leave_section()
    assert vp.camera.state() == before and vp.cplane is plane
    assert vp.section is None and vp.view_title() == "Top"
    assert vp._clip_vectors(vp.cut_key) == []


def test_a_named_view_leaves_the_section(win):
    vp = win.active_viewport
    _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    vp.set_view("front")
    assert vp.section is None and vp.view_title() == "Front"
    assert vp.cplane.name == "World Front"


def test_undoview_steps_out_of_one_opened_in_a_pane_and_back_in(win):
    vp = win.active_viewport
    section, = _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    win.switch_space("model")
    vp.start_view_history()
    assert vp.open_section(section.id) and win.open_tab == "model"
    vp.note_view_change(now=1e9)
    assert vp.undo_view() and vp.section is None
    assert vp.view_title() == "Top"
    assert vp.redo_view() and vp.section == section.id


def test_the_view_follows_the_section_moved_and_turned(win):
    vp = win.active_viewport
    section, = _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    vp.camera.zoom(3)
    vp.camera.target = np.array([2.0, 3.0, 1.0])
    distance = vp.camera.distance

    win.scene.replace_shape(section.id,
                            g.translate(section.shape, (0, 1, 0)))
    assert vp.camera.target == pytest.approx((2, 4, 1))
    assert vp.cplane.to_world(0, 0)[1] == pytest.approx(4)

    win.scene.replace_shape(section.id, g.rotate(
        win.scene.get(section.id).shape, (5, 4, 0), (0, 0, 1), 90))
    assert _looks(vp) == pytest.approx((-1, 0, 0), abs=1e-9)
    assert vp.camera.target == pytest.approx((5, 1, 1))
    assert vp.camera.distance == distance


def test_deleting_the_section_goes_back(win):
    vp = win.active_viewport
    before = vp.camera.state()
    section, = _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    win.scene.remove(section.id)
    assert vp.section is None and vp.camera.state() == before


def test_names_run_on_and_one_clear_of_the_model_is_an_elevation(win):
    vp = win.active_viewport
    _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    vp.leave_section()
    _draw(win, "5,-1,0", "5,9,0", "20,3,0")
    vp.leave_section()
    names = [o.name for o in _draw(win, "-1,-5,0", "11,-5,0", "5,20,0")]
    assert names == ["A-A", "B-B", "Elevation 1"]


def test_a_new_name_shows_wherever_the_section_is_named(win):
    section, = _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    win.scene.update(section.id, name="Ansicht Süd")
    vp = win.active_viewport
    assert win._viewport_title(vp).startswith("Ansicht Süd ")
    win.selection.clear()
    page = win.properties.view_page
    page.refresh()
    assert page.views.item(0).text() == "Ansicht Süd"
    vp.leave_section()
    page.views.setCurrentRow(0)
    page._restore_view()
    assert vp.section == section.id


def test_a_level_line_in_front_makes_a_floor_plan(win):
    vp = win.active_viewport
    vp.set_view("front")
    _draw(win, "-1,0,1", "11,0,1", "5,0,-9")
    assert _looks(vp) == pytest.approx((0, 0, -1), abs=1e-9)
    right, up = vp.camera.right_up()
    assert right == pytest.approx((1, 0, 0), abs=1e-9)
    assert up == pytest.approx((0, 1, 0), abs=1e-9)


def test_points_that_say_nothing_are_asked_for_again(win):
    win.processor.run("sectionview")
    for p in ("-1,3,0", "-1,3,0", "11,3,0", "5,3,0"):
        win.processor.provide_text(p)
    assert win.processor.busy and not clipping.sections_of(win.scene)
    win.processor.provide_text("5,9,0")
    assert len(clipping.sections_of(win.scene)) == 1


def test_a_locked_model_view_stays_locked_behind_the_tab(win):
    vp = win.active_viewport
    vp.camera.locked = True
    before = vp.camera.state()
    section, = _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    assert vp.section == section.id and not vp.camera.locked
    win.switch_space("model")
    assert vp.section is None and vp.camera.state() == before
    assert vp.camera.locked


def test_a_copy_is_cut_by_itself_alone(win):
    section, = _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    copy = win.scene.add(section.shape, name="Copy")
    win.scene.update(copy.id, clip_plane=dict(section.clip_plane))
    copy = win.scene.get(copy.id)
    assert clipping.cuts_in(copy, clipping.section_key(copy.id))
    assert not clipping.cuts_in(copy, clipping.section_key(section.id))


def test_it_survives_a_save_and_an_open(win, tmp_path):
    section, = _draw(win, "-1,3,0", "11,3,0", "5,20,0")
    vp = win.active_viewport
    camera = vp.camera.state()
    path = str(tmp_path / "house.byrd")
    win.store_view_settings()
    from blackbyrd3d.fileio import native
    native.save_scene(win.scene, path)
    native.load_scene(win.scene, path)
    win.apply_view_settings()
    assert vp.section == section.id and vp.view_title() == "A-A"
    assert vp.camera.state() == pytest.approx(camera)
    assert math.isclose(vp.cplane.to_world(0, 0)[1], 3)


@pytest.mark.parametrize("base", [0, 5000, 600000])
@pytest.mark.parametrize("angle", [17, 33, 61])
def test_the_card_keeps_what_is_drawn_in_a_slanted_cut(base, angle):
    """In the card's own float32, a point in the cut comes out in sight."""
    from types import SimpleNamespace

    from blackbyrd3d.ui.viewport import (Viewport, anchored_clips,
                                         clip_equation)
    from blackbyrd3d.utils.math3d import ANCHOR_NEAR
    lo, hi = np.full(3, float(base)), np.full(3, base + 20.0)
    a = math.radians(angle)
    along = np.array([math.cos(a), math.sin(a), 0])
    normal = np.array([-along[1], along[0], 0])
    middle = (lo + hi) / 2
    give = Viewport._clip_give(
        SimpleNamespace(camera=SimpleNamespace(drawing_bounds=(lo, hi))))
    assert give < 0.01
    anchor = middle if base > ANCHOR_NEAR else None
    eq = np.array(anchored_clips([clip_equation(middle, normal)],
                                 anchor)[0], float)
    eq[3] += give
    points = middle + np.linspace(-9, 9, 200)[:, None] * along
    if anchor is not None:
        points = points - anchor
    sides = (points.astype(np.float32) * eq[:3].astype(np.float32)).sum(
        axis=1, dtype=np.float32) + np.float32(eq[3])
    assert (sides >= 0).all()
