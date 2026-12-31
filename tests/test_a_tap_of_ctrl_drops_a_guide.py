"""A tap of Ctrl drops a temporary guide to snap and line up to (SmartTrack).

Ctrl already means other things while a point is wanted, so most of what
can go wrong here is a tap being heard where nobody tapped: Ctrl+Z, the
Ctrl+click elevator, Ctrl held for a while and let go.
"""

import json
from unittest.mock import MagicMock

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui import ctrl_tap

CTRL = Qt.KeyboardModifier.ControlModifier


def _viewport(base=None):
    QApplication.instance() or QApplication([])
    from blackbyrd3d.ui.viewport import Viewport
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(800, 600)
    vp.set_point_mode(True)
    vp.snap_base = base
    return vp


def _pixel(vp, point):
    scr = vp.camera.project(np.asarray([point], float), vp.width(),
                            vp.height())[0]
    return float(scr[0]), float(scr[1])


# -- the guide itself --

def test_a_tap_drops_a_guide_where_a_click_would_land():
    vp = _viewport()
    px, py = _pixel(vp, (5.0, 3.0, 0.0))
    click = vp.world_point_at(px, py)
    assert vp.tap_guide(px, py)
    assert np.allclose(vp.snaps.guides[0], click)


def test_the_cursor_snaps_to_a_guide():
    vp = _viewport()
    vp.snaps.guides.append((5.0, 3.0, 0.0))
    px, py = _pixel(vp, (5.0, 3.0, 0.0))
    assert np.allclose(vp.world_point_at(px + 6, py - 5), (5.0, 3.0, 0.0))
    assert vp._active_snap[1] == "guide"


def test_a_guide_works_with_the_object_snaps_off():
    """You put it there for this drawing; it is not one of the object snaps."""
    vp = _viewport()
    vp.snaps.enabled = False
    vp.snaps.guides.append((5.0, 3.0, 0.0))
    px, py = _pixel(vp, (5.0, 3.0, 0.0))
    assert np.allclose(vp.world_point_at(px + 4, py), (5.0, 3.0, 0.0))


def test_a_second_tap_on_a_guide_takes_it_back():
    vp = _viewport()
    vp.snaps.guides.append((5.0, 3.0, 0.0))
    px, py = _pixel(vp, (5.0, 3.0, 0.0))
    assert vp.tap_guide(px + 4, py)
    assert vp.snaps.guides == []


def test_no_guide_without_a_point_being_picked():
    vp = _viewport()
    vp.set_point_mode(False)
    assert not vp.tap_guide(400, 300)
    assert vp.snaps.guides == []


def test_guides_and_the_rail_in_use_are_drawn(monkeypatch):
    """Asked of the drawing code, since the tests may have no OpenGL."""
    from blackbyrd3d.ui import viewport as module
    vp = _viewport()
    vp.snaps.guides.append((5.0, 3.0, 0.0))
    px, py = _pixel(vp, (5.0, -6.0, 0.0))
    vp.world_point_at(px + 3, py)

    drawn = []

    class Buffer:
        def update(self, pts):
            drawn.append(len(pts))

    monkeypatch.setattr(module, "GL", MagicMock())
    monkeypatch.setattr(vp, "_preview", Buffer())
    monkeypatch.setattr(vp, "_draw_lines", lambda *a, **k: None)
    monkeypatch.setattr(vp, "_draw_markers_in", lambda *a, **k: None)
    vp._draw_preview(None)
    assert drawn == [2, 4, 1]               # rail, guide, snap marker


# -- lining up --

def test_the_cursor_lines_up_with_a_guide_along_each_cplane_axis():
    vp = _viewport()
    vp.snaps.guides.append((5.0, 3.0, 0.0))

    px, py = _pixel(vp, (5.0, -6.0, 0.0))
    pt = vp.world_point_at(px + 4, py)
    assert pt[0] == pytest.approx(5.0) and pt[1] < 0
    assert vp._active_snap[1] == "track"
    assert np.allclose(vp._guide_rails[0][0], (5.0, 3.0, 0.0))

    px, py = _pixel(vp, (-7.0, 3.0, 0.0))
    pt = vp.world_point_at(px, py + 4)
    assert pt[1] == pytest.approx(3.0) and pt[0] < 0


def test_two_guides_give_the_corner_their_rails_cross_at():
    vp = _viewport()
    vp.snaps.guides.extend([(5.0, 3.0, 0.0), (-4.0, -6.0, 0.0)])
    px, py = _pixel(vp, (5.0, -6.0, 0.0))
    pt = vp.world_point_at(px + 3, py + 3)
    assert np.allclose(pt, (5.0, -6.0, 0.0))
    assert len(vp._guide_rails) == 2


def test_away_from_every_rail_nothing_happens():
    vp = _viewport()
    free = vp.world_point_at(600, 150)
    vp.snaps.guides.append((-8.0, -8.0, 0.0))
    assert np.allclose(vp.world_point_at(600, 150), free)
    assert vp._guide_rails == [] and vp._active_snap is None


def test_a_guide_above_the_cplane_lines_up_without_lifting_the_point():
    """Sharing an X with something must not take its height as well."""
    vp = _viewport()
    vp.snaps.guides.append((5.0, 3.0, 7.0))
    px, py = _pixel(vp, (5.0, -6.0, 0.0))
    pt = vp.world_point_at(px + 3, py)
    assert pt[0] == pytest.approx(5.0) and pt[2] == pytest.approx(0.0)


def test_ortho_keeps_its_line_and_the_guide_says_where_along_it():
    vp = _viewport(base=(0.0, 0.0, 0.0))
    vp.ortho = True
    vp.snaps.guides.append((5.0, 3.0, 0.0))
    px, py = _pixel(vp, (5.0, 0.0, 0.0))
    pt = vp.world_point_at(px + 3, py + 3)
    assert np.allclose(pt, (5.0, 0.0, 0.0))


def test_a_rail_beats_the_grid_on_the_coordinate_it_holds():
    vp = _viewport()
    vp.grid_snap, vp.grid_snap_step = True, 1.0
    vp.snaps.guides.append((5.25, 3.0, 0.0))
    px, py = _pixel(vp, (5.25, -6.0, 0.0))
    pt = vp.world_point_at(px + 2, py)
    assert pt[0] == pytest.approx(5.25)
    assert pt[1] == pytest.approx(round(pt[1]))


def test_a_held_direction_runs_out_to_a_guide():
    vp = _viewport(base=(0.0, 0.0, 0.0))
    vp.point_axis = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
    vp.snaps.guides.append((5.0, 3.0, 0.0))
    px, py = _pixel(vp, (5.0, 3.0, 0.0))
    assert np.allclose(vp.world_point_at(px, py), (5.0, 0.0, 0.0))


def test_a_held_direction_stops_level_with_a_guide_off_to_the_side():
    """The cursor need not reach the guide: being on its rail is enough."""
    vp = _viewport(base=(0.0, 0.0, 0.0))
    vp.point_axis = ((10.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    vp.snaps.guides.append((-5.0, 6.0, 0.0))
    px, py = _pixel(vp, (2.0, 6.0, 0.0))
    assert np.allclose(vp.world_point_at(px + 3, py + 3), (10.0, 6.0, 0.0))
    assert vp._active_snap[1] == "track"
    assert np.allclose(vp._guide_rails[0][0], (-5.0, 6.0, 0.0))


def test_a_held_direction_ignores_a_guide_it_is_nowhere_near():
    vp = _viewport(base=(0.0, 0.0, 0.0))
    vp.point_axis = ((10.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    vp.snaps.guides.append((-5.0, 6.0, 0.0))
    px, py = _pixel(vp, (2.0, -9.0, 0.0))
    assert vp.world_point_at(px, py)[1] < 0
    assert vp._guide_rails == []


def test_a_guide_above_the_axis_gives_an_elevator_its_height():
    vp = _viewport(base=(0.0, 0.0, 0.0))
    vp.point_axis = ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    vp.snaps.guides.append((3.0, 0.0, 7.0))
    px, py = _pixel(vp, (0.0, 0.0, 7.0))
    assert np.allclose(vp.world_point_at(px + 3, py), (0.0, 0.0, 7.0))


# -- telling a tap from everything else Ctrl does --

@pytest.fixture
def window(tmp_path, monkeypatch):
    from blackbyrd3d import app as app_module
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setenv("SERP3D_CONFIG", str(path))
    win = app_module.MainWindow()
    win.set_view_layout("single")
    win.show()
    win.activateWindow()
    QApplication.processEvents()

    # the cursor of the offscreen platform stays where the test left it
    class Cursor:
        at = win.viewport.mapToGlobal(QPoint(400, 300))

        @classmethod
        def pos(cls):
            return cls.at

    monkeypatch.setattr(app_module, "QCursor", Cursor)
    win.cursor_for_test = Cursor
    yield win
    win.processor.cancel()
    win.mark_saved()
    win.close()
    QApplication.processEvents()


def _tap(widget):
    QTest.keyPress(widget, Qt.Key.Key_Control, CTRL)
    QTest.keyRelease(widget, Qt.Key.Key_Control)


def test_a_tap_is_heard_with_the_command_line_holding_the_keyboard(window):
    window.run_command("polyline")
    window.command_line.focus()
    _tap(window.command_line.input)
    assert len(window.viewport.snaps.guides) == 1


def test_a_tap_with_no_command_running_does_nothing(window):
    _tap(window.viewport)
    assert window.viewport.snaps.guides == []


def test_a_tap_over_a_panel_is_nobodys_guide(window):
    window.run_command("polyline")
    window.cursor_for_test.at = window.viewport.mapToGlobal(QPoint(-40, -40))
    _tap(window.viewport)
    assert window.viewport.snaps.guides == []


def test_a_key_pressed_with_ctrl_is_not_a_tap(window):
    window.run_command("polyline")
    vp = window.viewport
    QTest.keyPress(vp, Qt.Key.Key_Control, CTRL)
    QTest.keyClick(vp, Qt.Key.Key_K, CTRL)
    QTest.keyRelease(vp, Qt.Key.Key_Control)
    assert vp.snaps.guides == []


def test_the_elevator_click_is_not_a_tap(window):
    window.run_command("polyline")
    vp = window.viewport
    QTest.keyPress(vp, Qt.Key.Key_Control, CTRL)
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, CTRL, QPoint(400, 300))
    QTest.keyRelease(vp, Qt.Key.Key_Control)
    assert vp.snaps.guides == []
    assert vp.dir_lock is not None


def test_ctrl_held_and_let_go_is_not_a_tap(window, monkeypatch):
    monkeypatch.setattr(ctrl_tap, "TAP_SECONDS", 0.0)
    window.run_command("polyline")
    _tap(window.viewport)
    assert window.viewport.snaps.guides == []


def test_shift_and_ctrl_together_are_not_a_tap(window):
    window.run_command("polyline")
    vp = window.viewport
    both = CTRL | Qt.KeyboardModifier.ShiftModifier
    QTest.keyPress(vp, Qt.Key.Key_Control, both)
    QTest.keyRelease(vp, Qt.Key.Key_Control, Qt.KeyboardModifier.ShiftModifier)
    assert vp.snaps.guides == []


# -- how long one lasts --

def test_guides_last_as_long_as_the_command(window):
    vp = window.viewport
    window.run_command("line")
    _tap(vp)
    vp.pointPicked.emit((-20.0, 0.0, 0.0))
    QApplication.processEvents()
    assert len(vp.snaps.guides) == 1, "gone between two points of one command"
    vp.pointPicked.emit((-20.0, 9.0, 0.0))
    QApplication.processEvents()
    assert not window.processor.busy
    assert vp.snaps.guides == []


def test_a_rectangles_width_lines_up_after_its_length_is_typed(window):
    """A typed length leaves the width held to one axis: the rails must
    still answer there, or a width can't be matched to anything."""
    vp = window.viewport
    window.run_command("rectangle")
    vp.pointPicked.emit((0.0, 0.0, 0.0))
    QApplication.processEvents()
    vp.snaps.guides.append((-5.0, 6.0, 0.0))
    window.processor.provide_text("10")
    QApplication.processEvents()
    assert vp.point_axis is not None and len(vp.snaps.guides) == 1

    px, py = _pixel(vp, (2.0, 6.0, 0.0))
    point = vp.world_point_at(px + 3, py + 3)
    assert point[1] == pytest.approx(6.0)
    vp.pointPicked.emit(point)
    QApplication.processEvents()
    assert not window.processor.busy
    rect = window.scene.all()[-1]
    from blackbyrd3d.core import geometry as g
    _lo, hi = g.bbox(rect.shape)
    assert hi[1] == pytest.approx(6.0)


def test_cancelling_the_command_clears_them(window):
    vp = window.viewport
    window.run_command("polyline")
    _tap(vp)
    window.processor.cancel()
    assert vp.snaps.guides == []


# -- the lines between guides --

def test_the_line_between_two_guides_snaps():
    vp = _viewport()
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 10.0, 0.0)]
    px, py = _pixel(vp, (3.0, 3.0, 0.0))
    point = vp.world_point_at(px + 3, py)
    assert vp._active_snap[1] == "track"
    assert point[0] == pytest.approx(point[1], abs=1e-6)
    assert 2.0 < point[0] < 4.0
    assert vp._guide_rails == [((0.0, 0.0, 0.0), (10.0, 10.0, 0.0))]


def test_the_line_shows_only_near_the_cursor():
    vp = _viewport()
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 10.0, 0.0)]
    px, py = _pixel(vp, (7.0, 2.0, 0.0))
    vp.world_point_at(px, py)
    assert ((0.0, 0.0, 0.0), (10.0, 10.0, 0.0)) not in vp._guide_rails


def test_every_pair_of_guides_makes_a_line():
    vp = _viewport()
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0)]
    px, py = _pixel(vp, (3.0, 7.0, 0.0))
    point = vp.world_point_at(px, py)
    assert vp._guide_rails == [((10.0, 0.0, 0.0), (0.0, 10.0, 0.0))]
    assert point[0] + point[1] == pytest.approx(10.0, abs=1e-6)


def test_the_line_runs_on_past_its_guides():
    vp = _viewport()
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 10.0, 0.0)]
    px, py = _pixel(vp, (16.0, 16.0, 0.0))
    point = vp.world_point_at(px + 3, py)
    assert vp._active_snap[1] == "track"
    assert point[0] == pytest.approx(point[1], abs=1e-6)
    assert point[0] > 14.0
    assert vp._guide_rails == [((0.0, 0.0, 0.0), (10.0, 10.0, 0.0))]


def test_the_line_snaps_where_it_crosses_an_edge():
    from blackbyrd3d.core import geometry as g
    vp = _viewport()
    vp.snaps.types["near"] = False
    vp.scene.add(g.make_line((-5.0, 14.0, 0.0), (25.0, 14.0, 0.0)))
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 10.0, 0.0)]
    px, py = _pixel(vp, (14.6, 14.6, 0.0))
    point = vp.world_point_at(px + 2, py)
    assert vp._active_snap[1] == "int"
    assert point == pytest.approx((14.0, 14.0, 0.0), abs=1e-6)
    assert vp._guide_rails == [((0.0, 0.0, 0.0), (10.0, 10.0, 0.0))]


def test_beside_the_edge_the_crossing_beats_near():
    from blackbyrd3d.core import geometry as g
    vp = _viewport()
    vp.snaps.types["near"] = True
    vp.scene.add(g.make_line((-5.0, 14.0, 0.0), (25.0, 14.0, 0.0)))
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 10.0, 0.0)]
    px, py = _pixel(vp, (14.3, 14.3, 0.0))
    point = vp.world_point_at(px + 1, py)
    assert vp._active_snap[1] == "int"
    assert point == pytest.approx((14.0, 14.0, 0.0), abs=1e-6)
    assert vp._guide_rails == [((0.0, 0.0, 0.0), (10.0, 10.0, 0.0))]


def test_a_guide_tapped_on_a_face_lies_on_it_and_its_line_meets_the_edge():
    """Past a command's first point too, not on the CPlane under the box."""
    from blackbyrd3d.core import geometry as g
    vp = _viewport()
    vp.snaps.types["near"] = False
    vp.scene.add(g.make_box((-30.0, -30.0, 0.0), 40.0, 40.0, 5.0))
    for spot in ((-8.0, 0.0, 5.0), (0.0, 1.0, 5.0)):
        assert vp.tap_guide(*_pixel(vp, spot))
    assert [gd[2] for gd in vp.snaps.guides] == pytest.approx([5.0, 5.0])
    px, py = _pixel(vp, (9.6, 2.2, 5.0))
    point = vp.world_point_at(px, py)
    assert vp._active_snap[1] == "int"
    assert point[0] == pytest.approx(10.0, abs=1e-6)
    assert point[2] == pytest.approx(5.0, abs=1e-6)


def test_perp_lands_on_the_line_beyond_its_guides():
    vp = _viewport(base=(15.0, 8.0, 0.0))
    vp.snaps.types["perp"] = True
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0)]
    px, py = _pixel(vp, (15.0, 0.0, 0.0))
    point = vp.world_point_at(px + 4, py)
    assert vp._active_snap[1] == "perp"
    assert point == pytest.approx((15.0, 0.0, 0.0), abs=1e-9)


def test_the_middle_of_a_guide_line_snaps_as_mid():
    vp = _viewport()
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 4.0, 0.0)]
    px, py = _pixel(vp, (5.0, 2.0, 0.0))
    point = vp.world_point_at(px + 4, py + 3)
    assert vp._active_snap[1] == "mid"
    assert point == pytest.approx((5.0, 2.0, 0.0), abs=1e-9)
    assert vp._guide_rails == [((0.0, 0.0, 0.0), (10.0, 4.0, 0.0))]


def test_perp_lands_square_on_a_guide_line():
    vp = _viewport(base=(2.0, 8.0, 0.0))
    vp.snaps.types["perp"] = True
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0)]
    px, py = _pixel(vp, (2.0, 0.0, 0.0))
    point = vp.world_point_at(px + 4, py)
    assert vp._active_snap[1] == "perp"
    assert point == pytest.approx((2.0, 0.0, 0.0), abs=1e-9)
    assert vp._guide_rails == [((0.0, 0.0, 0.0), (10.0, 0.0, 0.0))]


def test_mid_on_guide_lines_follows_the_mid_switch():
    vp = _viewport()
    vp.snaps.types["mid"] = False
    vp.snaps.guides += [(0.0, 0.0, 0.0), (10.0, 4.0, 0.0)]
    px, py = _pixel(vp, (5.0, 2.0, 0.0))
    vp.world_point_at(px + 4, py + 3)
    assert vp._active_snap is None or vp._active_snap[1] != "mid"


# -- where one guide's rail crosses an edge --

@pytest.mark.parametrize("near", [True, False])
def test_a_single_guides_rail_snaps_where_it_crosses_an_edge(near):
    from blackbyrd3d.core import geometry as g
    vp = _viewport(base=(0.0, 0.0, 0.0))
    vp.snaps.types["near"] = near
    vp.snaps.types["perp"] = False
    vp.scene.add(g.make_line((0.0, 0.0, 0.0), (0.0, 20.0, 0.0)))
    vp.snaps.guides.append((9.0, 6.0, 0.0))
    px, py = _pixel(vp, (0.0, 6.0, 0.0))
    point = vp.world_point_at(px + 3, py + 2)
    assert vp._active_snap[1] == "int"
    assert point == pytest.approx((0.0, 6.0, 0.0), abs=1e-6)
    assert vp._guide_rails[0][0] == (9.0, 6.0, 0.0)


def test_a_rail_crossing_lands_on_the_edge_not_at_the_guides_height():
    from blackbyrd3d.core import geometry as g
    vp = _viewport()
    vp.scene.add(g.make_line((0.0, 0.0, 0.0), (0.0, 20.0, 0.0)))
    vp.snaps.guides.append((9.0, 6.0, 4.0))
    px, py = _pixel(vp, (0.0, 6.0, 0.0))
    assert vp.world_point_at(px + 2, py) == pytest.approx((0.0, 6.0, 0.0),
                                                          abs=1e-6)


def test_a_rail_crossing_follows_the_int_switch():
    from blackbyrd3d.core import geometry as g
    vp = _viewport()
    vp.snaps.types["int"] = False
    vp.scene.add(g.make_line((0.0, 0.0, 0.0), (0.0, 20.0, 0.0)))
    vp.snaps.guides.append((9.0, 6.0, 0.0))
    px, py = _pixel(vp, (0.0, 6.0, 0.0))
    vp.world_point_at(px + 2, py)
    assert vp._active_snap[1] != "int"


def test_an_edge_running_along_the_rail_has_no_crossing():
    from blackbyrd3d.core import geometry as g
    vp = _viewport()
    vp.scene.add(g.make_line((-10.0, 6.0, 0.0), (9.0, 6.0, 0.0)))
    vp.snaps.guides.append((9.0, 6.0, 0.0))
    px, py = _pixel(vp, (-6.0, 6.0, 0.0))
    vp.world_point_at(px, py + 2)
    assert vp._active_snap[1] != "int"
