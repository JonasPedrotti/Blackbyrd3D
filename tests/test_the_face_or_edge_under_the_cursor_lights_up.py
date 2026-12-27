"""Where a command asks for a face or an edge, the one a click would take
lights up before the click (#3)."""

import time

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.commands.base import SelectReq
from blackbyrd3d.core import geometry as g
from blackbyrd3d.ui import viewport as vp_mod
from tests.test_viewport_perf import _FakeGpu, _GLRecorder


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "as"))
    w = MainWindow()
    w.show()
    w.viewport.resize(800, 600)
    w.viewport.set_view("top")
    try:
        yield w
    finally:
        w.processor.cancel()
        w.mark_saved()
        w.close()


def _px(pane, point):
    x, y, _z = pane.camera.project(np.array([point], float),
                                   pane.width(), pane.height())[0]
    return float(x), float(y)


def _hover(pane, point):
    pane._hover_px = QPointF(*_px(pane, point))
    pane._aim_at_part()
    return pane._part_hover


def _top(shape):
    faces = g.faces_of(shape)
    return max(range(len(faces)),
               key=lambda i: g.face_point_normal(faces[i])[0][2])


def _box(w, at=(0, 0, 0), size=10):
    obj = w.scene.add(g.make_box(at, size, size, size))
    w.viewport.zoom_extents()
    return obj


def test_a_face_prompt_lights_the_face_and_nothing_else_does(window):
    box, pane = _box(window), window.viewport
    assert _hover(pane, (5, 5, 10)) is None
    window.processor.run("mate")
    assert _hover(pane, (5, 5, 10)) == (box.id, "face", _top(box.shape))
    assert _hover(pane, (500, 500, 0)) is None
    _hover(pane, (5, 5, 10))
    window.processor.cancel()
    assert pane._part_hover is None
    assert pane._part_finder is None


def test_an_edge_prompt_lights_the_edge(window):
    box, pane = _box(window), window.viewport
    window.processor.run("filletedge")
    hit = _hover(pane, (5, 0, 10))
    assert hit is not None and hit[:2] == (box.id, "edge")


def test_moving_the_mouse_is_enough(window):
    box, pane = _box(window), window.viewport
    window.processor.run("mate")
    x, y = _px(pane, (5, 5, 10))
    QTest.mouseMove(pane, QPoint(round(x) + 3, round(y)))
    QTest.mouseMove(pane, QPoint(round(x), round(y)))
    # a slow machine looks up to 100 ms later (_aim_soon)
    due = time.monotonic() + 5
    while pane._part_hover is None and time.monotonic() < due:
        QTest.qWait(10)
    assert pane._part_hover == (box.id, "face", _top(box.shape))


def test_what_the_prompt_turns_down_stays_dark(window):
    box, pane = _box(window), window.viewport
    window.processor.run("mate")
    window.processor.request.kinds = ("surface",)
    assert _hover(pane, (5, 5, 10)) is None
    window.processor.request.kinds = ("solid",)
    assert _hover(pane, (5, 5, 10)) is not None
    box.locked = True
    assert _hover(pane, (5, 5, 10)) is None


def test_a_click_takes_the_lit_face_with_another_part_under_it(window):
    """Seen from the top, a click on two parts over each other used to open
    the object list, whose answer names no face."""
    low, pane = _box(window), window.viewport
    high = _box(window, at=(0, 0, 20))
    window.processor.run("mate")
    lit = _hover(pane, (5, 5, 30))
    assert lit == (high.id, "face", _top(high.shape))
    x, y = _px(pane, (5, 5, 30))
    QTest.mouseClick(pane, Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier,
                     QPoint(round(x), round(y)))
    req = window.processor.request
    assert isinstance(req, SelectReq)
    assert req.marked == (lit,)
    assert low.id != high.id


BOTH = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier


def _hold_both(w):
    """Ctrl and Shift go down, the keyboard being the command line's."""
    QTest.keyPress(w.command_line.input, Qt.Key.Key_Control)
    QTest.keyPress(w.command_line.input, Qt.Key.Key_Shift,
                   Qt.KeyboardModifier.ControlModifier)


def _let_go(w):
    QTest.keyRelease(w.command_line.input, Qt.Key.Key_Shift, BOTH)
    QTest.keyRelease(w.command_line.input, Qt.Key.Key_Control)


def test_ctrl_shift_lights_what_its_click_would_take(window):
    box, pane = _box(window), window.viewport
    for point, kind in (((5, 5, 10), "face"), ((5, 0, 10), "edge"),
                        ((0, 0, 10), "vertex")):
        pane._hover_px = QPointF(*_px(pane, point))
        _hold_both(window)
        assert pane._part_timer.isActive(), "The keys alone are enough"
        pane._aim_at_part()
        lit = pane._part_hover
        assert lit is not None and lit[:2] == (box.id, kind)
        assert lit == pane.pick_subobject(*_px(pane, point))
        if kind == "vertex":
            assert pane._part_dot == pytest.approx(point, abs=1e-6)
        _let_go(window)
        assert pane._part_hover is None, "Dark again without the keys"
    assert not window.selection.subobjects


def test_ctrl_shift_lights_nothing_where_the_click_means_something_else(
        window):
    box, pane = _box(window), window.viewport
    pane.hold_part_chord(True)
    assert _hover(pane, (5, 5, 10)) is not None
    assert _hover(pane, (500, 500, 0)) is None
    window.processor.run("line")
    assert pane._live_finder() is None, "A click is a point of the line"
    window.processor.cancel()
    window.selection.set([box.id])
    pane.gumball.hit_test = lambda x, y: ("center", 0)
    assert _hover(pane, (5, 5, 10)) is None, "The gumball takes the press"


def test_a_tall_part_seen_from_inside_its_height_gives_its_near_face(window):
    """Zoomed in, the parallel eye plane sinks into the part, and the ray
    started behind the face on show."""
    tall, pane = window.scene.add(
        g.make_box((0, 0, 0), 10, 10, 500)), window.viewport
    pane.zoom_extents()
    pane.camera.distance = 5.0
    assert pane.camera.position[2] < 500
    window.processor.run("mate")
    at = pane.camera.target
    assert _hover(pane, at) == (tall.id, "face", _top(tall.shape))


def test_a_faces_outline_is_its_border_not_its_triangles():
    from blackbyrd3d.core.scene import Scene
    box = Scene().add(g.boolean_difference(
        g.make_box((0, 0, 0), 10, 10, 10),
        g.make_cylinder((5, 5, -1), 2, 20)))
    mesh = box.mesh
    tris, lines = vp_mod.part_outline(mesh, "face", _top(box.shape))
    length = np.linalg.norm(lines[:, 1] - lines[:, 0], axis=1).sum()
    assert len(tris) and len(tris) % 3 == 0
    assert length == pytest.approx(40 + 2 * np.pi * 2, rel=0.01)


def test_it_is_drawn_without_taking_the_object_out_of_its_batch(monkeypatch):
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.core.selection import SelectionManager
    monkeypatch.setattr(vp_mod, "GL", _GLRecorder())
    scene = Scene()
    view = vp_mod.Viewport(scene, SelectionManager(scene))
    view.resize(800, 600)
    view._mesh_prog, view._line_prog, view._thick_prog = 11, 12, 13

    class _Bucket:
        def __init__(self):
            self.uploads, self.vao, self.count = [], 1, 6

        def update(self, data):
            self.uploads.append(np.asarray(data))

    view._preview, view._preview_thick = _Bucket(), _Bucket()
    box = scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    view._gpu[box.id] = _FakeGpu(mesh_key=box.mesh.uid, tris=36)
    view.zoom_extents()

    def draw():
        v = view.camera.view_matrix()
        view._draw_objects(view.camera.proj_matrix(800, 600) @ v, v)
        return len(view._preview.uploads), len(view._preview_thick.uploads)

    assert draw() == (0, 0)
    kept = view._batched_kept
    view._set_part_hover((box.id, "face", 0))
    assert draw() == (1, 2)
    assert view._batched_kept is kept       # nothing worked out again
    # a rebuilt object has other faces under the same numbers
    scene.replace_shape(box.id, g.make_box((0, 0, 0), 20, 10, 10))
    assert scene.get(box.id).mesh.uid != view._part_mesh
    assert draw() == (1, 2)


def test_mate_lights_a_round_edge_with_its_centre(window):
    pin, pane = window.scene.add(
        g.make_cylinder((0, 0, 0), 5, 10)), window.viewport
    pane.zoom_extents()
    window.processor.run("mate")
    d = 5 / np.sqrt(2)
    part = _hover(pane, (d, d, 10))
    assert part is not None and part[:2] == (pin.id, "edge")
    assert np.allclose(pane._part_dot, (0, 0, 10), atol=1e-6)
    # at the seam too, where the data has a corner and nothing is to see
    part = _hover(pane, (5, 0, 10))
    assert part is not None and part[:2] == (pin.id, "edge")


def test_mate_lights_locked_parts_only_as_the_target(window):
    box, pane = _box(window), window.viewport
    other = _box(window, at=(40, 0, 0))
    window.scene.update(box.id, locked=True)
    window.processor.run("mate")
    assert _hover(pane, (4, 6, 10)) is None
    window.processor.click_part(other.id, "face", 0)
    assert _hover(pane, (4, 6, 10)) == (box.id, "face", _top(box.shape))
    window.processor.cancel()
    assert pane.pick_object(*_px(pane, (4, 6, 10))) is None


@pytest.mark.parametrize("projection", ["perspective", "parallel"])
def test_a_hidden_edge_running_up_close_does_not_beat_the_hole(window,
                                                               projection):
    """The long edge at the back starts nearer the eye than the hole, but
    passes under the cursor behind the plate."""
    pane = window.viewport
    plate = window.scene.add(g.boolean_difference(
        g.make_box((0, 0, 0), 60, 20, 6),
        g.make_cylinder((10, 10, -1), 2, 20)))
    pane.set_view("perspective")
    pane.camera.projection = projection
    pane.camera.azimuth, pane.camera.elevation = np.radians((-60, 30))
    pane.zoom_extents()
    pane.camera.distance *= 2.5          # the hole is a few pixels wide
    window.processor.run("mate")
    for turn in np.linspace(0.3, 5.9, 12):
        rim = (10 + 2 * np.cos(turn), 10 + 2 * np.sin(turn), 6)
        part = _hover(pane, rim)
        assert part is not None and part[:2] == (plate.id, "edge")
        assert np.allclose(pane._part_dot, (10, 10, 6), atol=1e-5)


def _rect(w, at=(20, 0, 0)):
    x, y, z = at
    obj = w.scene.add(g.make_rectangle((x, y, z), (x + 10.0, y + 10.0, z)))
    w.viewport.zoom_extents()
    return obj


def _click(pane, point):
    x, y = _px(pane, point)
    QTest.mouseClick(pane, Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier,
                     QPoint(round(x), round(y)))


@pytest.mark.parametrize("command", ["fillet", "chamfer"])
def test_fillet_and_chamfer_light_the_side_of_a_curve(window, command):
    box, rect, pane = _box(window), _rect(window), window.viewport
    window.processor.run(command)
    assert _hover(pane, (5, 0, 10))[:2] == (box.id, "edge")
    assert _hover(pane, (5, 5, 10)) is None, "A click there wants an edge"
    first = _hover(pane, (28, 0, 0))
    assert first[:2] == (rect.id, "side")
    _click(pane, (28, 0, 0))
    assert "second curve" in window.processor.request.prompt
    second = _hover(pane, (30, 2, 0))
    assert second[:2] == (rect.id, "side") and second != first
    assert _hover(pane, (5, 0, 10)) is None, "Only a curve is taken now"
    _tris, lines = vp_mod.part_outline(rect.mesh, *second[1:])
    assert np.linalg.norm(lines[:, 1] - lines[:, 0],
                          axis=1).sum() == pytest.approx(10)


@pytest.mark.parametrize("command", ["fillet", "chamfer"])
def test_all_lights_the_whole_object(window, command):
    box, rect, pane = _box(window), _rect(window), window.viewport
    window.processor.run(command)
    window.processor.provide_text("All")
    assert _hover(pane, (5, 5, 10)) == (box.id, "object", 0)
    assert _hover(pane, (28, 0, 0)) == (rect.id, "object", 0)
    tris, lines = vp_mod.part_outline(box.mesh, "object", 0)
    assert len(tris) == 36 and len(lines) == 12
    _click(pane, (5, 5, 10))
    _click(pane, (28, 0, 0))
    window.processor.provide_text("")
    window.processor.provide_text("1")
    assert not window.processor.busy
    assert pane._part_hover is None
    assert len(g.faces_of(window.scene.get(box.id).shape)) == 26


def test_two_curves_in_one_place_still_open_the_list(window, monkeypatch):
    _rect(window), _rect(window)
    pane, asked = window.viewport, []
    monkeypatch.setattr(pane, "_offer_the_stack",
                        lambda ids=None, *_a: asked.append(ids) or True)
    window.processor.run("fillet")
    assert _hover(pane, (28, 0, 0)) is not None
    _click(pane, (28, 0, 0))
    assert len(asked) == 1 and len(asked[0]) == 2
