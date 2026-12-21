"""Control points that are showing can be snapped to, by Point."""

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.viewport import Viewport

POLES = [(0, 0, 0), (5, 12, 0), (15, -12, 0), (20, 0, 0)]
_NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def pane():
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(800, 600)
    vp.set_view("top")
    vp.grid_snap = False
    vp.camera.target = np.array([10.0, 0.0, 0.0])
    vp.camera.distance = 60.0
    obj = scene.add(g.make_control_curve(POLES))
    vp.cv_enabled.add(obj.id)
    return vp, obj


def _px(vp, at):
    x, y = vp.camera.project(np.asarray([at], float), vp.width(),
                             vp.height())[0][:2]
    return float(x), float(y)


def test_a_pick_lands_on_a_point_off_the_curve(pane):
    vp, _obj = pane
    x, y = _px(vp, POLES[1])
    hit = vp._snap_at(x + 3, y)
    assert hit is not None and hit[1] == "point"
    assert np.allclose(hit[0], POLES[1])
    assert np.allclose(vp._point_at(x + 3, y), POLES[1])


def test_points_that_are_off_do_not_snap(pane):
    vp, _obj = pane
    vp.cv_enabled.clear()
    assert vp._snap_at(*_px(vp, POLES[1])) is None


def test_the_point_snap_switches_them(pane):
    vp, _obj = pane
    vp.snaps.types["point"] = False
    assert vp._snap_at(*_px(vp, POLES[1])) is None


def test_the_end_of_the_curve_is_still_an_end(pane):
    vp, _obj = pane
    assert vp._snap_at(*_px(vp, POLES[0]))[1] == "end"


def test_a_line_held_to_an_axis_reads_off_a_point(pane):
    vp, _obj = pane
    vp.point_axis = ((0, 0, 0), (1, 0, 0))
    assert np.allclose(vp._point_at(*_px(vp, POLES[1])), (5, 0, 0))


def test_a_face_in_front_does_not_cover_a_point_drawn_over_it(pane):
    vp, _obj = pane
    vp.display_mode = "shaded"
    box = vp.scene.add(g.make_box((-5, 5, 2), 30, 20, 3))
    assert box.mesh.has_faces
    x, y = _px(vp, POLES[1])
    hider = vp.snap_hider()
    assert hider is not None and hider(np.asarray(POLES[1], float))
    hit = vp._snap_at(x, y)
    assert hit is not None and np.allclose(hit[0], POLES[1])


def _drag(vp, start, to):
    gb = vp.gumball
    assert gb.begin_drag(("move", 0), *_px(vp, start), _NONE)
    return gb._snapped(*_px(vp, to))


def test_a_dragged_point_snaps_to_its_neighbours_but_not_itself(pane):
    vp, obj = pane
    vp.selection.toggle_subobject(obj.id, "cv", 1)
    assert np.allclose(_drag(vp, POLES[1], POLES[2]), POLES[2])
    assert vp.gumball._snapped(*_px(vp, POLES[1])) is None


def test_a_dragged_object_snaps_to_another_curves_points(pane):
    vp, _obj = pane
    line = vp.scene.add(g.make_line((0, -20, 0), (4, -20, 0)))
    vp.selection.set([line.id])
    assert np.allclose(_drag(vp, (2, -20, 0), POLES[1]), POLES[1])


def _mouse(vp, kind, at, held=Qt.MouseButton.LeftButton):
    at = QPointF(*at)
    button = (Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove
              else Qt.MouseButton.LeftButton)
    event = QMouseEvent(kind, at, at, button, held, _NONE)
    {QEvent.Type.MouseButtonPress: vp.mousePressEvent,
     QEvent.Type.MouseMove: vp.mouseMoveEvent,
     QEvent.Type.MouseButtonRelease: vp.mouseReleaseEvent}[kind](event)


def _pole(vp, obj, i):
    return g.get_control_points(vp.scene.get(obj.id).shape)[i]


def test_a_point_dragged_with_the_mouse_snaps(pane):
    vp, obj = pane
    vp.scene.add(g.make_line((8, 16, 0), (30, 18, 0)))
    _mouse(vp, QEvent.Type.MouseButtonPress, _px(vp, POLES[1]))
    assert vp._cv_drag is not None
    x, y = _px(vp, (8, 16, 0))
    _mouse(vp, QEvent.Type.MouseMove, (x + 4, y + 3))
    assert np.allclose(_pole(vp, obj, 1), (8, 16, 0))
    assert vp._marked_snap()[1] == "end"
    x, y = _px(vp, POLES[2])
    _mouse(vp, QEvent.Type.MouseMove, (x + 4, y))
    assert np.allclose(_pole(vp, obj, 1), POLES[2])
    _mouse(vp, QEvent.Type.MouseButtonRelease, (x + 4, y),
           Qt.MouseButton.NoButton)
    assert vp._marked_snap() is None and vp._active_snap is None


def test_a_shaky_click_does_not_snap_the_point_away(pane):
    vp, obj = pane
    x, y = _px(vp, POLES[1])
    a, b = _px(vp, (0, 0, 0)), _px(vp, (1, 0, 0))
    near = 8.0 / (b[0] - a[0])
    vp.scene.add(g.make_line((5 + near, 12, 0), (30, 18, 0)))
    _mouse(vp, QEvent.Type.MouseButtonPress, (x, y))
    _mouse(vp, QEvent.Type.MouseMove, (x + 1, y))
    assert np.linalg.norm(np.subtract(_pole(vp, obj, 1), POLES[1])) < near / 2


def _spans(shape):
    return [g.curve_length(e) for e in g.edges_of(shape)]


def test_a_polyline_corner_cannot_land_on_its_neighbour(pane):
    vp, _obj = pane
    vp.cv_enabled.clear()
    corners = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (20, 10, 0)]
    obj = vp.scene.add(g.make_polyline(corners))
    vp.cv_enabled.add(obj.id)
    _mouse(vp, QEvent.Type.MouseButtonPress, _px(vp, corners[1]))
    _mouse(vp, QEvent.Type.MouseMove, _px(vp, corners[2]))
    assert min(_spans(vp.scene.get(obj.id).shape)) > 1e-6
    # its far end is no neighbour
    _mouse(vp, QEvent.Type.MouseMove, _px(vp, corners[3]))
    assert np.allclose(_pole(vp, obj, 1), corners[3])


def test_points_moved_together_may_pass_each_others_places():
    line = g.make_polyline([(0, 0, 0), (10, 0, 0), (20, 0, 0), (20, 9, 0)])
    moved = line
    for i, at in ((1, (20, 0, 0)), (2, (30, 0, 0))):
        moved = g.move_control_point(moved, i, at)
    g.refuse_collapse(line, moved)
    with pytest.raises(g.GeometryError):
        g.refuse_collapse(line, g.move_control_point(line, 1, (0, 0, 0)))
