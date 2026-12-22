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
