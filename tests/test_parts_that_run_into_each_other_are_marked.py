"""Pose marks parts that run into others, and leaves alone those that did
so before."""

import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import joints


def _door(scene):
    """A door on a post it reaches into, and a wall it swings into."""
    post = scene.add(g.make_box((-5, -5, -10), 10, 10, 30), name="Post")
    door = scene.add(g.make_box((-2, -2, 0), 30, 4, 3), name="Door")
    wall = scene.add(g.make_box((-20, 15, 0), 40, 5, 10), name="Wall")
    hinge = joints.add(scene, joints.HINGE, door.id, post.id, (0, 0, 0),
                       (0, 0, 1))
    return post, door, wall, hinge


def _start(scene):
    return {o.id: o.shape for o in scene.all()}


def test_a_part_turned_into_another_is_found(env):
    scene = env[0]
    _post, door, wall, hinge = _door(scene)
    start, memo = _start(scene), {}
    clear = joints.reach(scene, hinge, 30.0)
    assert joints.clashes(scene, clear.parts, start, memo) == frozenset()
    into = joints.reach(scene, hinge, 90.0)
    assert joints.clashes(scene, into.parts, start, memo) == {door.id,
                                                              wall.id}


def test_after_the_move_it_is_found_as_well(env):
    scene = env[0]
    _post, door, wall, hinge = _door(scene)
    start = _start(scene)
    joints.set_value(scene, hinge, 90.0)
    assert joints.clashes(scene, {}, start, {}) == {door.id, wall.id}


def _leaf(scene):
    """A leaf that reaches into the tall block it turns on."""
    block = scene.add(g.make_box((-5, -5, -10), 10, 25, 30), name="Block")
    leaf = scene.add(g.make_box((-2, -2, 0), 30, 4, 3), name="Leaf")
    hinge = joints.add(scene, joints.HINGE, leaf.id, block.id, (0, 0, 0),
                       (0, 0, 1))
    return block, leaf, hinge


def test_a_part_turned_into_what_it_turns_on_is_found(env):
    scene = env[0]
    block, leaf, hinge = _leaf(scene)
    start = _start(scene)
    joints.set_value(scene, hinge, 90.0)
    assert joints.clashes(scene, {}, start, {}) == {block.id, leaf.id}


def test_a_part_turned_where_it_was_made_into_its_base_is_no_clash(env):
    scene = env[0]
    _block, _leaf_part, hinge = _leaf(scene)
    start = _start(scene)
    joints.set_value(scene, hinge, -20.0)
    assert joints.clashes(scene, {}, start, {}) == frozenset()


def test_the_cells_of_a_part_are_filled_once(env, monkeypatch):
    from blackbyrd3d.core import interference
    scene = env[0]
    _post, _door_part, _wall, hinge = _door(scene)
    filled = []
    real = interference.Cells.__init__
    def counted(self, *args):
        filled.append(1)
        real(self, *args)
    monkeypatch.setattr(interference.Cells, "__init__", counted)
    start = _start(scene)
    for value in (20.0, 60.0, 90.0):
        joints.clashes(scene, joints.reach(scene, hinge, value).parts,
                       start, {})
    assert len(filled) == 3


def test_a_thin_part_through_a_wall_is_found(env):
    scene = env[0]
    wall = scene.add(g.make_box((0, 0, 0), 100, 10, 100), name="Wall")
    pin = scene.add(g.make_box((40, -30, 40), 1, 20, 1), name="Pin")
    start = _start(scene)
    m = np.eye(4)
    m[1, 3] = 25
    assert joints.clashes(scene, {pin.id: m}, start, {}) == {wall.id,
                                                            pin.id}


def test_touching_is_no_clash(env):
    scene = env[0]
    a = scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    b = scene.add(g.make_box((10, 0, 0), 10, 10, 10))
    start = _start(scene)
    m = np.eye(4)
    m[:3, 3] = (0, 0, 5)
    assert joints.clashes(scene, {b.id: m}, start, {}) == frozenset()
    assert a.id not in joints.clashes(scene, {b.id: m}, start, {})


def test_pose_marks_names_and_lets_go(env):
    scene, sel, _hist, ctx, proc = env
    said = []
    ctx.add_echo_listener(said.append)
    _post, door, wall, _hinge = _door(scene)
    proc.run("pose")
    proc.provide_text("30")
    assert not getattr(sel, "clashes", None)
    proc.provide_text("90")
    assert sel.clashes == {door.id, wall.id}
    assert "Door, Wall run into each other." in said
    proc.provide_text("0")
    assert not sel.clashes
    proc.provide_text("90")
    proc.provide_text("")
    assert not proc.busy and not getattr(sel, "clashes", None)


def test_a_part_is_marked_while_it_is_dragged(tmp_path, monkeypatch):
    from PySide6.QtTest import QTest
    from blackbyrd3d.app import MainWindow
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "as"))
    w = MainWindow()
    w.show()
    try:
        _post, door, wall, hinge = _door(w.scene)
        w.joints_panel.refresh()
        w.joints_panel.preview(joints.find(w.scene, hinge.id), 90.0)
        for _ in range(40):
            if getattr(w.selection, "clashes", None):
                break
            QTest.qWait(25)
        assert w.selection.clashes == {door.id, wall.id}
        assert w.scene.get(door.id).shape is _start(w.scene)[door.id]
    finally:
        w.processor.cancel()
        w.mark_saved()
        w.close()


def test_a_part_moved_on_its_joint_is_not_measured_again(env, monkeypatch):
    scene = env[0]
    _post, door, wall, hinge = _door(scene)
    start = _start(scene)
    joints.clashes(scene, {}, start, {})
    for value in (30.0, 60.0, 90.0):
        joints.set_value(scene, hinge, value)
    measured = []
    real = joints._marks
    monkeypatch.setattr(joints, "_marks",
                        lambda shape: (measured.append(1), real(shape))[1])
    assert joints.clashes(scene, {}, start, {}) == {door.id, wall.id}
    assert not measured
