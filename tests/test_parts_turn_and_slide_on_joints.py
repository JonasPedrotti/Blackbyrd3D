"""Joints: what `joint` makes, how it follows its parts, and `pose`."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import joints


def _pair(scene, kind=joints.HINGE, at=(0.0, 0.0, 0.0)):
    """A base and an arm lying along x, joined at `at` about z."""
    x, y, z = at
    base = scene.add(g.make_box((x - 5, y - 5, z - 10), 10, 10, 10))
    arm = scene.add(g.make_box((x - 2, y - 2, z), 30, 4, 3))
    axis = (0, 0, 1) if kind == joints.HINGE else (1, 0, 0)
    return base, arm, joints.add(scene, kind, arm.id, base.id, at, axis)


def _middle(scene, obj):
    return np.mean(scene.get(obj.id).bbox(), axis=0)


def test_a_value_turns_the_part_and_is_read_back_from_where_it_is(env):
    scene = env[0]
    base, arm, joint = _pair(scene)
    joints.set_value(scene, joint, 90.0)
    assert np.allclose(_middle(scene, arm), (0, 13, 1.5), atol=1e-5)
    assert np.allclose(_middle(scene, base), (0, 0, -5), atol=1e-5)
    assert joint.value() == pytest.approx(90.0)
    for value in (170.0, -170.0, 33.3, 0.0):
        joints.set_value(scene, joint, value)
        assert joint.value() == pytest.approx(value, abs=1e-9)


@pytest.mark.parametrize("at", [(0.0, 0.0, 0.0),
                                (683879000.0, 5140940000.0, 1395000.0)])
def test_the_axis_goes_where_the_parts_are_moved_together(env, at):
    scene = env[0]
    base, arm, joint = _pair(scene, at=at)
    m = np.eye(4)
    m[:3, :3] = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]
    m[:3, 3] = np.array(at) - m[:3, :3] @ np.array(at) + (7, 8, 9)
    scene.move([base.id, arm.id], m)
    joints.follow(scene)
    assert joints.problem(scene, joint) is None
    origin, axis = joint.axis_now()
    assert np.allclose(origin, np.add(at, (7, 8, 9)), atol=1e-4)
    assert np.allclose(axis, (0, -1, 0), atol=1e-7)
    joints.set_value(scene, joint, 45.0)
    assert joints.problem(scene, joint) is None
    assert joint.value() == pytest.approx(45.0, abs=1e-5)


def test_turning_the_part_by_hand_about_the_axis_is_its_new_value(env):
    scene = env[0]
    _base, arm, joint = _pair(scene)
    scene.replace_shape(arm.id, g.rotate(scene.get(arm.id).shape,
                                         (0, 0, 0), (0, 0, 1), 25))
    joints.follow(scene)
    assert joint.value() == pytest.approx(25.0)
    assert joints.problem(scene, joint) is None


def test_a_part_moved_off_says_so_and_update_takes_it_as_it_is(env):
    scene = env[0]
    _base, arm, joint = _pair(scene)
    scene.move([arm.id], (0, 0, 4))
    joints.follow(scene)
    assert joints.problem(scene, joint) == joints.APART
    assert np.allclose(_middle(scene, arm), (13, 0, 5.5), atol=1e-5)
    joints.update(scene, joint.id)
    assert joints.problem(scene, joint) is None and joint.value() == 0.0
    joints.set_value(scene, joint, 90)
    assert np.allclose(_middle(scene, arm), (0, 13, 5.5), atol=1e-5)


def test_a_value_brings_back_a_part_moved_off(env):
    scene = env[0]
    _base, arm, joint = _pair(scene)
    scene.move([arm.id], (3, 0, 4))
    joints.set_value(scene, joint, 0.0)
    assert joints.problem(scene, joint) is None
    assert np.allclose(_middle(scene, arm), (13, 0, 1.5), atol=1e-5)


def test_changing_a_part_leaves_its_joint_alone(env):
    scene = env[0]
    _base, arm, joint = _pair(scene)
    joints.set_value(scene, joint, 90.0)
    scene.snapshot()
    drilled = g.boolean_difference(scene.get(arm.id).shape,
                                   g.make_cylinder((0, 20, -1), 1, 10))
    scene.replace_shape(arm.id, drilled)
    joints.follow(scene)
    assert joints.problem(scene, joint) is None
    assert joint.value() == pytest.approx(90.0)
    joints.set_value(scene, joint, 0.0)
    assert np.allclose(_middle(scene, arm), (13, 0, 1.5), atol=1e-5)
    assert g.volume(scene.get(arm.id).shape) == pytest.approx(
        g.volume(drilled))


def test_limits_hold_the_value(env):
    scene = env[0]
    _base, _arm, joint = _pair(scene)
    joints.change(scene, joint.id, low=-10.0, high=200.0)
    joint = scene.joints[0]
    joints.set_value(scene, joint, 900.0)
    assert joint.value() == pytest.approx(200.0)
    joints.set_value(scene, joint, -90.0)
    assert joint.value() == pytest.approx(-10.0)


@pytest.mark.parametrize("limits", [{"high": 45.0}, {"low": -45.0}])
def test_a_value_on_its_only_limit_is_not_read_a_turn_away(env, limits):
    scene = env[0]
    _base, arm, joint = _pair(scene)
    joints.change(scene, joint.id, **limits)
    joint = scene.joints[0]
    (end,) = limits.values()
    for past in (1e-9, -1e-9):
        scene.replace_shape(arm.id, g.rotate(
            scene.get(arm.id).shape, (0, 0, 0), (0, 0, 1),
            end + past - joint.value()))
        joints.follow(scene)
        assert joint.value() == pytest.approx(end)


def test_what_hangs_on_a_part_goes_along_and_a_locked_one_stays(env):
    scene = env[0]
    base, arm, hinge = _pair(scene)
    tool = scene.add(g.make_box((26, -1, 3), 4, 2, 2))
    second = joints.add(scene, joints.HINGE, tool.id, arm.id, (27, 0, 3),
                        (0, 0, 1))
    joints.set_value(scene, hinge, 90.0)
    assert np.allclose(_middle(scene, tool), (0, 28, 4), atol=1e-5)
    assert second.value() == pytest.approx(0.0, abs=1e-9)
    assert joints.joint_of(scene, tool.id) is second
    assert joints.joint_of(scene, arm.id) is hinge
    assert joints.joint_of(scene, base.id) is None
    # the end of the chain held instead: now the base swings
    scene.update(tool.id, locked=True)
    ids, sense = joints.moving(scene, hinge)
    assert set(ids) == {base.id} and sense == -1
    assert joints.joint_of(scene, base.id) is hinge
    at = _middle(scene, tool)
    joints.set_value(scene, hinge, 0.0)
    assert np.allclose(_middle(scene, tool), at, atol=1e-9)
    assert hinge.value() == pytest.approx(0.0, abs=1e-9)
    scene.update(base.id, locked=True)
    with pytest.raises(g.GeometryError):
        joints.set_value(scene, hinge, 10.0)


def test_a_group_is_one_part(env):
    scene = env[0]
    _base, arm, joint = _pair(scene)
    bolt = scene.add(g.make_cylinder((20, 0, 3), 1, 2))
    scene.update_many([arm.id, bolt.id], group_id="arm")
    joints.set_value(scene, joint, 90.0)
    assert np.allclose(_middle(scene, bolt)[:2], (0, 20), atol=1e-5)


def test_undo_takes_a_pose_and_a_joint_back(env):
    scene, _sel, history, _ctx, _proc = env
    _base, arm, joint = _pair(scene)
    history.checkpoint("pose")
    joints.set_value(scene, joint, 40.0)
    history.undo()
    joints.follow(scene)
    assert scene.joints[0].value() == pytest.approx(0.0, abs=1e-9)
    assert joints.problem(scene, scene.joints[0]) is None
    history.redo()
    joints.follow(scene)
    assert scene.joints[0].value() == pytest.approx(40.0)
    history.checkpoint("delete")
    scene.remove(arm.id)
    assert "gone" in joints.problem(scene, scene.joints[0])
    history.undo()
    joints.follow(scene)
    assert joints.problem(scene, scene.joints[0]) is None


def test_joints_are_saved_imported_and_scaled(env, tmp_path):
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio import native
    scene = env[0]
    _base, _arm, hinge = _pair(scene)
    _b, _a, rail = _pair(scene, joints.SLIDER, (100.0, 0.0, 0.0))
    joints.set_value(scene, hinge, 30.0)
    joints.set_value(scene, rail, 12.0)
    joints.change(scene, rail.id, high=20.0, home=5.0,
                  span=(0.0, 8.0))
    path = str(tmp_path / "joints.byrd")
    native.save_scene(scene, path)
    opened = Scene()
    native.load_scene(opened, path)
    joints.follow(opened)
    assert [j.value() for j in opened.joints] == pytest.approx([30.0, 12.0])
    assert [joints.problem(opened, j) for j in opened.joints] == [None, None]
    assert opened.joints[1].high == 20.0 and opened.joints[1].home == 5.0
    other = Scene()
    other.units = "cm"
    native.merge_scene(other, path)
    native.merge_scene(other, path)
    joints.follow(other)
    assert [j.value() for j in other.joints] == pytest.approx(
        [30.0, 1.2, 30.0, 1.2])
    assert [joints.problem(other, j) for j in other.joints] == [None] * 4
    assert len({j.name for j in other.joints}) == 4
    assert other.joints[1].high == pytest.approx(2.0)
    assert other.joints[1].home == pytest.approx(0.5)
    assert opened.joints[1].span == (0.0, 8.0)
    assert other.joints[1].span == pytest.approx((0.0, 0.8))


def test_a_file_without_joints_stays_readable_for_older_releases(
        env, tmp_path):
    import json
    import zipfile

    from blackbyrd3d.fileio import native
    scene = env[0]
    scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    path = str(tmp_path / "plain.byrd")
    native.save_scene(scene, path)
    with zipfile.ZipFile(path) as z:
        doc = json.loads(z.read("document.json"))
    assert doc["version"] < 15 and "joints" not in doc


# -- the commands --

def _edge(shape, length, at):
    """The index of the edge this long whose middle is at `at`."""
    for i, edge in enumerate(g.edges_of(shape)):
        pts = g.sample_curve(edge, 9)
        if (abs(g.curve_length(edge) - length) < 1e-6
                and np.allclose(np.mean([pts[0], pts[-1]], axis=0), at,
                                atol=1e-6)):
            return i
    raise AssertionError("no such edge")


def _click(proc, obj, index):
    proc.click_part(obj.id, "edge", index)


def test_a_door_is_hinged_on_its_edge_where_it_stands(env):
    scene, _sel, _history, _ctx, proc = env
    frame = scene.add(g.make_box((-10, 0, 0), 10, 10, 200))
    door = scene.add(g.make_box((0, 0, 0), 80, 4, 200))
    scene.update(frame.id, locked=True)
    before = door.shape
    proc.run("hinge")
    _click(proc, door, _edge(door.shape, 200, (0, 0, 100)))
    _click(proc, frame, _edge(frame.shape, 200, (0, 0, 100)))
    assert not proc.busy and len(scene.joints) == 1
    assert scene.get(door.id).shape is before
    assert scene.joints[0].kind == joints.HINGE
    proc.run("pose")
    proc.provide_text("90")
    lo, hi = scene.get(door.id).bbox()
    assert max(abs(lo[0]), abs(hi[0])) < 4.001
    proc.provide_text("Hinge 01=-90")
    assert scene.joints[0].value() == pytest.approx(-90.0)
    proc.cancel()
    assert scene.get(door.id).shape is before
    proc.run("pose")
    proc.provide_text("30")
    proc.provide_text("")
    assert not proc.busy
    assert scene.joints[0].value() == pytest.approx(30.0)


def test_a_slider_is_brought_to_its_axis_and_esc_puts_it_back(env):
    scene, _sel, _history, _ctx, proc = env
    rod = scene.add(g.make_cylinder((0, 0, 0), 3, 100))
    sleeve = scene.add(g.boolean_difference(
        g.make_cylinder((50, 0, 0), 6, 20), g.make_cylinder((50, 0, -1), 3,
                                                            30)))
    before = sleeve.shape

    def bore(shape):
        return next(i for i, f in enumerate(g.faces_of(shape))
                    if joints.axis_offers(shape, "face", i))

    for end in (proc.cancel, lambda: proc.provide_text("")):
        proc.run("slider")
        proc.click_part(sleeve.id, "face", bore(sleeve.shape))
        proc.click_part(rod.id, "face", bore(rod.shape))
        assert proc.busy
        assert np.allclose(_middle(scene, sleeve)[:2], (0, 0), atol=1e-5)
        end()
        if not scene.joints:
            assert scene.get(sleeve.id).shape is before
    joint = scene.joints[0]
    assert joint.kind == joints.SLIDER
    z = _middle(scene, sleeve)[2]
    joints.set_value(scene, joint, 15.0)
    assert abs(_middle(scene, sleeve)[2] - z) == pytest.approx(15.0, abs=1e-5)


def test_a_drawer_stays_where_it_is_and_runs_along_its_edge(env):
    scene, _sel, _history, _ctx, proc = env
    cabinet = scene.add(g.boolean_difference(
        g.make_box((0, 0, 0), 50, 40, 30), g.make_box((4, -1, 4), 42, 37, 22)))
    drawer = scene.add(g.make_box((4, -10, 4), 42, 36, 22))
    before = drawer.shape
    proc.run("slider")
    _click(proc, drawer, _edge(drawer.shape, 36, (4, 8, 26)))
    _click(proc, cabinet, _edge(cabinet.shape, 40, (0, 20, 30)))
    assert not proc.busy and scene.get(drawer.id).shape is before
    joint = scene.joints[0]
    ends = joints.lit(scene, joint.id)[2]
    assert np.allclose(sorted(ends.tolist()), [(0, 0, 30), (0, 40, 30)])
    y = _middle(scene, drawer)[1]
    joints.set_value(scene, joint, 12.0)
    moved = _middle(scene, drawer)
    assert abs(moved[1] - y) == pytest.approx(12.0, abs=1e-5)
    assert np.allclose(moved[[0, 2]], (25, 15), atol=1e-5)


def test_line_draws_the_axis_and_the_parts_stay(env):
    scene, _sel, _history, _ctx, proc = env
    base = scene.add(g.make_box((0, 0, 0), 50, 40, 10))
    arm = scene.add(g.make_box((0, 0, 10), 30, 10, 5))
    before = arm.shape
    proc.run("hinge")
    for text in ("Line", "5,5,0", "5,5,0", "5,5,30"):   # one point twice
        proc.provide_text(text)
    _click(proc, arm, _edge(arm.shape, 30, (15, 0, 15)))
    _click(proc, base, _edge(base.shape, 50, (25, 0, 0)))
    assert not proc.busy and scene.get(arm.id).shape is before
    joint = scene.joints[0]
    assert joint.axis == pytest.approx((0, 0, 1))
    assert joint.span == pytest.approx((0, 30))
    joints.set_value(scene, joint, 90.0)
    assert np.allclose(_middle(scene, arm), (5, 15, 12.5), atol=1e-5)


@pytest.mark.parametrize("way", [1, -1])
def test_a_drawer_stops_at_the_back_and_comes_all_the_way_out(env, way):
    scene = env[0]
    cabinet = scene.add(g.boolean_difference(
        g.make_box((0, 0, 0), 50, 40, 30), g.make_box((4, -1, 4), 42, 37, 22)))
    drawer = scene.add(g.make_box((4, -10, 4), 42, 36, 22))
    ends = joints.travel(scene, drawer.id, cabinet.id, (4, 18, 26),
                         (0, way, 0), (-18.0, 18.0))
    assert ends == pytest.approx((-26, 10) if way > 0 else (-10, 26),
                                 abs=1e-4)


def test_a_carriage_stays_on_its_rail(env):
    scene = env[0]
    rail = scene.add(g.make_box((0, 0, 0), 60, 4, 4))
    block = scene.add(g.make_box((5, 4, 0), 10, 8, 4))
    assert joints.travel(scene, block.id, rail.id, (0, 4, 4), (1, 0, 0),
                         (0.0, 60.0)) == pytest.approx((-5, 45), abs=1e-4)


def test_a_round_rail_is_as_long_as_its_face():
    rail = g.make_cylinder((2, 3, 4), 3, 40)
    spans = [joints.span_of(rail, "face", i, (2, 3, 10), (0, 0, 1))
             for i in range(len(g.faces_of(rail)))]
    assert [s for s in spans if s] == [pytest.approx((-6, 34))]


def _door(scene):
    frame = scene.add(g.make_box((-10, 0, 0), 10, 10, 200))
    door = scene.add(g.make_box((0, 0, 0), 80, 4, 200))
    scene.update(frame.id, locked=True)
    return frame, door


def test_a_selected_part_needs_only_the_axis_it_goes_on(env):
    scene, sel, _history, _ctx, proc = env
    frame, door = _door(scene)
    before = door.shape
    sel.set([door.id])
    proc.run("hinge")
    _click(proc, frame, _edge(frame.shape, 200, (0, 0, 100)))
    assert not proc.busy and scene.get(door.id).shape is before
    joint = scene.joints[0]
    assert (joint.part.id, joint.base.id) == (door.id, frame.id)


def test_a_selected_part_can_still_give_its_own_axis(env):
    scene, sel, _history, _ctx, proc = env
    frame, door = _door(scene)
    sel.set([door.id])
    proc.run("hinge")
    _click(proc, door, _edge(door.shape, 200, (0, 0, 100)))
    assert proc.busy and not scene.joints
    _click(proc, frame, _edge(frame.shape, 200, (0, 0, 100)))
    assert not proc.busy and scene.joints[0].part.id == door.id


def test_line_with_a_selected_part_asks_only_for_the_other(env):
    scene, sel, _history, _ctx, proc = env
    frame, door = _door(scene)
    sel.set([door.id])
    proc.run("hinge")
    for text in ("Line", "0,0,0", "0,0,50"):
        proc.provide_text(text)
    _click(proc, frame, _edge(frame.shape, 200, (-10, 0, 100)))
    assert not proc.busy and scene.joints[0].part.id == door.id


def test_a_locked_or_mixed_selection_is_asked_as_usual(env):
    scene, sel, _history, _ctx, proc = env
    frame, door = _door(scene)
    for ids in ([frame.id], [frame.id, door.id]):
        sel.set(ids)
        proc.run("hinge")
        assert "on the part that moves" in proc.prompt_text()
        proc.cancel()


def test_a_second_hinge_on_the_same_axis_is_fine(env):
    scene, _sel, _history, _ctx, proc = env
    frame = scene.add(g.make_box((-10, 0, 0), 10, 10, 200))
    door = scene.add(g.make_box((0, 0, 0), 80, 4, 200))
    joints.add(scene, joints.HINGE, door.id, frame.id, (0, 0, 0), (0, 0, 1))
    proc.run("hinge")
    _click(proc, door, _edge(door.shape, 200, (0, 0, 100)))
    _click(proc, frame, _edge(frame.shape, 200, (0, 0, 100)))
    assert not proc.busy and len(scene.joints) == 2
    joints.set_value(scene, scene.joints[1], 30.0)
    assert [j.value() for j in scene.joints] == pytest.approx([30.0, 30.0])


def _open_circle(scene):
    """A base with two posts, an arm on the one and a longer on the other."""
    base = scene.add(g.make_box((0, 0, -5), 60, 5, 5))
    scene.update(base.id, locked=True)
    made = []
    for x, length in ((0, 30), (40, 45)):
        arm = scene.add(g.make_box((x, 0, 0), length, 5, 5))
        joints.add(scene, joints.HINGE, arm.id, base.id, (x, 0, 0), (0, 0, 1))
        made.append(arm)
    return made


def test_the_last_joint_closes_the_circle(env):
    scene, _sel, _history, _ctx, proc = env
    one, two = _open_circle(scene)
    proc.run("hinge")
    _click(proc, two, _edge(two.shape, 5, (85, 0, 2.5)))
    _click(proc, one, _edge(one.shape, 5, (30, 0, 2.5)))
    assert not proc.busy and len(scene.joints) == 3
    assert [joints.problem(scene, j) for j in joints.follow(scene)] == [
        None] * 3
    proc.run("undo")
    assert len(scene.joints) == 2
    assert scene.get(two.id).bbox()[1][0] == pytest.approx(85, abs=1e-5)


def test_a_circle_that_cannot_close_changes_nothing(env):
    scene, _sel, _history, ctx, proc = env
    one, _two = _open_circle(scene)
    short = scene.add(g.make_box((55, 0, 0), 3, 5, 5))
    base = scene.all()[0]
    joints.add(scene, joints.HINGE, short.id, base.id, (55, 0, 0), (0, 0, 1))
    before = short.shape, one.shape
    said = []
    ctx.echo = said.append
    proc.run("hinge")
    _click(proc, short, _edge(short.shape, 5, (58, 0, 2.5)))
    _click(proc, one, _edge(one.shape, 5, (0, 0, 2.5)))
    assert "Nothing was changed" in said[-1]
    assert len(scene.joints) == 3
    assert (scene.get(short.id).shape, scene.get(one.id).shape) == before


# -- in the window --

@pytest.fixture
def window(tmp_path, monkeypatch):
    from blackbyrd3d.app import MainWindow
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


def test_the_tab_comes_with_an_inserted_file(window, tmp_path):
    from PySide6.QtTest import QTest

    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio import native
    source = Scene()
    _pair(source)
    path = str(tmp_path / "joints.byrd")
    native.save_scene(source, path)
    native.merge_scene(window.scene, path)
    QTest.qWait(50)
    page = window._lists.indexOf(window.joints_panel)
    tabs = window._lists_title.tabs
    assert tabs.isTabVisible(page)
    for _ in range(40):
        if tabs.rect().contains(tabs.tabRect(page)):
            break
        QTest.qWait(50)
    assert tabs.rect().contains(tabs.tabRect(page))


@pytest.mark.parametrize("mode", ["wireframe", "shaded"])
def test_the_edge_under_the_part_that_moves_can_be_its_rail(window, mode):
    scene, pane = window.scene, window.viewport
    cabinet = scene.add(g.boolean_difference(
        g.make_box((0, 0, 0), 50, 40, 30), g.make_box((4, -1, 4), 42, 37, 22)))
    drawer = scene.add(g.make_box((4, -10, 4), 42, 36, 22))
    pane.set_view("front")
    pane.zoom_extents()
    pane.display_mode = mode
    x, y, _w = pane.camera.project(np.array([[25, 0, 26]], float),
                                   pane.width(), pane.height())[0]
    assert pane.pick_part(x, y, past=(drawer.id,))[:2] == (cabinet.id, "edge")
    # where nothing else is in sight it is still what was clicked
    x, y, _w = pane.camera.project(np.array([[25, -10, 15]], float),
                                   pane.width(), pane.height())[0]
    hit = pane.pick_part(x, y, past=(drawer.id,))
    assert hit is None if mode == "wireframe" else hit[0] == drawer.id


def test_a_lit_slider_axis_is_as_long_wherever_the_part_stands(env):
    scene = env[0]
    rail = scene.add(g.make_box((0, 0, 0), 60, 4, 4))
    block = scene.add(g.make_box((0, 4, 0), 10, 8, 4))
    joint = joints.add(scene, joints.SLIDER, block.id, rail.id,
                       (0, 4, 0), (1, 0, 0))
    first = joints.lit(scene, joint.id)[2]
    joints.set_value(scene, joint, 45.0)
    assert np.allclose(joints.lit(scene, joint.id)[2], first, atol=1e-6)


def test_set_takes_where_it_stands_for_home_and_limits(window):
    scene = window.scene
    _base, _arm, joint = _pair(scene)
    window.show_joints()
    row = window.joints_panel.rows[joint.id]

    def now():
        return joints.follow(scene)[0]

    window.run_command("pose")
    window.processor.provide_text("40")
    row.sets["high"].click()
    # Pose keeps what it did and goes on
    assert window.processor.active.name == "pose"
    assert now().value() == pytest.approx(40.0) == now().high
    window.processor.provide_text("Hinge 01=90")
    assert now().value() == pytest.approx(40.0)
    window.processor.provide_text("Hinge 01=-20")
    window.processor.provide_text("Done")
    row.sets["home"].click()
    assert now().home == pytest.approx(-20.0)
    row.sets["low"].click()
    assert now().low == pytest.approx(-20.0)
    joints.set_value(scene, now(), 40.0)
    window.joints_panel.refresh()
    row.sets["low"].click()                 # Min on Max
    assert now().low == pytest.approx(-20.0)
    row.home.click()
    assert now().value() == pytest.approx(-20.0)
    row.ends["home"].setText("10")
    row.ends["home"].editingFinished.emit()
    window.joints_panel.all_home()
    assert now().value() == pytest.approx(10.0)
    window.run_command("undo")
    window.run_command("undo")
    assert now().home == pytest.approx(-20.0)


def test_a_long_name_shows_from_its_start(window):
    _base, _arm, joint = _pair(window.scene)
    window.show_joints()
    joints.change(window.scene, joint.id, name="Boom cylinder at the foot")
    window.joints_panel.refresh()
    name = window.joints_panel.rows[joint.id].name
    assert name.cursorPosition() == 0
    assert "Boom cylinder at the foot" in name.toolTip()


def test_a_drag_turns_the_part_and_the_panel_follows(window):
    scene, pane = window.scene, window.viewport
    page = window._lists.indexOf(window.joints_panel)
    tabs = window._lists_title.tabs
    assert not tabs.isTabVisible(page)
    base, arm, joint = _pair(scene)
    window.show_joints()
    assert tabs.isTabVisible(page) and tabs.currentIndex() == page
    pane.zoom_extents()

    def px(p):
        x, y, _w = pane.camera.project(np.array([p], float), pane.width(),
                                       pane.height())[0]
        return float(x), float(y)

    window.run_command("pose")
    hand = window.processor.request.hand
    assert hand.grab(pane, *px((25, 1, 3)))
    before = scene.get(arm.id).shape
    for to in ((20, 15, 3), (-1, 25, 3)):
        hand.drag(pane, *px(to))
    assert scene.get(arm.id).shape is before
    assert set(window.selection.live_preview) == {arm.id}
    row = window.joints_panel.rows[joint.id]
    assert row.value.text().startswith("90")
    hand.drop()
    assert window.selection.live_preview is None
    joints.follow(scene)
    assert scene.joints[0].value() == pytest.approx(90.0, abs=0.2)
    assert not hand.grab(pane, *px((-4, -4, 0)))
    window.processor.provide_text("")
    assert not window.processor.busy
    row.home.click()
    assert scene.joints[0].value() == pytest.approx(0.0, abs=1e-9)
    window.run_command("undo")
    joints.follow(scene)
    assert scene.joints[0].value() == pytest.approx(90.0, abs=0.2)
    scene.move([arm.id], (0, 0, 5))
    window.joints_panel.refresh()
    assert not row.warning.isHidden() and row.slider.isHidden()
    row.update_btn.click()
    assert row.warning.isHidden()
    row.delete.click()
    assert not scene.joints and not window.joints_panel.rows
    assert scene.get(base.id) and scene.get(arm.id)
    window.run_command("undo")
    assert len(scene.joints) == 1
