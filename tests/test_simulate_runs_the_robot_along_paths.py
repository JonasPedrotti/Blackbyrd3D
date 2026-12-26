"""Simulate runs a robot along paths: its tool centre point onto each point,
the tool pointing as the path's tool angle says. A six-axis arm of boxes
in front of a T joint stands in for a real robot."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import joints, robot_sim, toolpath
from blackbyrd3d.core.linkage import Linkage


def _robot(scene, proc, reach_x=250):
    """Six hinges, z, y, y, x, y, x, the arm out along x at z=100, a nozzle
    on the end pointing along x; a T joint below it from `reach_x`."""
    base = scene.add(g.make_box((-20, -20, -10), 40, 40, 10), name="Base")
    scene.update(base.id, locked=True)
    boxes = [((-10, -10, 0), (20, 20, 100)), ((0, -8, 92), (200, 16, 16)),
             ((200, -7, 93), (150, 14, 14)), ((350, -6, 94), (20, 12, 12)),
             ((370, -6, 94), (20, 12, 12)), ((390, -6, 94), (10, 12, 12))]
    axes = [((0, 0, 0), (0, 0, 1)), ((0, 0, 100), (0, 1, 0)),
            ((200, 0, 100), (0, 1, 0)), ((350, 0, 100), (1, 0, 0)),
            ((370, 0, 100), (0, 1, 0)), ((390, 0, 100), (1, 0, 0))]
    links, last = [], base
    for (corner, size), (origin, axis) in zip(boxes, axes):
        part = scene.add(g.make_box(corner, *size), name=f"L{len(links)+1}")
        joints.add(scene, joints.HINGE, part.id, last.id, origin, axis)
        links.append(part)
        last = part
    nozzle = scene.add(g.make_cylinder((400, 0, 100), 4, 30, (1, 0, 0)),
                       name="Nozzle")
    proc.run("tool")
    proc.click_object(nozzle.id)
    proc.finish_selection()
    proc.provide((430, 0, 100))
    proc.provide_text("5")
    proc.click_object(links[-1].id)
    proc.finish_selection()
    plate = scene.add(g.make_box((reach_x, -50, 0), 100, 100, 5),
                      name="Plate")
    wall = scene.add(g.make_box((reach_x, -2.5, 5), 100, 5, 40),
                     name="Wall")
    return plate, wall


def _paths(scene, proc, plate, wall):
    env_sel = proc.ctx.selection
    env_sel.clear()
    proc.run("path")
    proc.provide_text("Touching")
    proc.click_object(plate.id)
    proc.click_object(wall.id)
    proc.finish_selection()
    proc.finish_selection()
    env_sel.clear()
    return [p for p in toolpath.paths(scene)
            if g.curve_length(p.shape) > 50]


def test_the_tool_is_brought_onto_a_point_and_along_a_way(env):
    scene, *_, proc = env
    _robot(scene, proc)
    tcp = toolpath.tcps(scene)[0]
    link = Linkage(scene, [tcp.id])
    at, beam = toolpath.tcp_of(tcp)
    goal = np.array([0.6, 0.0, -0.8])
    ok, miss, bent = link.aim(tcp.id, at, beam, (300, 30, 20), goal)
    assert ok and miss < 0.5 and bent < 1.0
    m = link.parts()[tcp.id]
    assert m[:3, :3] @ at + m[:3, 3] == pytest.approx((300, 30, 20), abs=0.5)


def test_a_run_reaches_both_sides_of_a_t_joint(env):
    scene, *_, proc = env
    plate, wall = _robot(scene, proc)
    paths = _paths(scene, proc, plate, wall)
    assert len(paths) == 2
    run = robot_sim.plan(scene, toolpath.tcps(scene)[0], paths)
    assert not run.missed()
    on = [s for s in run.stops if s.on_path]
    assert len(on) >= 2 * 3
    assert run.length > 0
    assert [s.t for s in run.stops] == sorted(s.t for s in run.stops)


def test_a_path_out_of_reach_is_said(env):
    scene, *_, proc = env
    plate, wall = _robot(scene, proc, reach_x=900)
    paths = _paths(scene, proc, plate, wall)
    run = robot_sim.plan(scene, toolpath.tcps(scene)[0], paths)
    assert run.missed()


def test_simulate_leaves_the_drawing_as_it_was(env):
    scene, sel, _, _, proc = env
    plate, wall = _robot(scene, proc)
    paths = _paths(scene, proc, plate, wall)
    before = {o.id: o.shape for o in scene.all()}
    proc.run("simulate")
    for p in paths:
        proc.click_object(p.id)
    proc.finish_selection()
    proc.provide_text("Done")
    assert {o.id: o.shape for o in scene.all()} == before
    assert getattr(sel, "live_preview", None) is None
    assert getattr(sel, "missed_points", None) is None


def test_the_run_falls_into_paths_and_moves_between(env):
    scene, *_, proc = env
    plate, wall = _robot(scene, proc)
    paths = _paths(scene, proc, plate, wall)
    run = robot_sim.plan(scene, toolpath.tcps(scene)[0], paths)
    spans = robot_sim.sections(run)
    assert [p for _a, _b, p in spans if p] == [p.id for p in paths]
    assert spans[0][2] == "" and spans[-1][2] == ""
    assert spans[0][0] == 0 and spans[-1][1] == pytest.approx(run.length)
    for (_a, b, _p), (c, _d, _q) in zip(spans, spans[1:]):
        assert b == c


def test_the_look_ahead_finds_a_part_in_the_way(env):
    scene, *_, proc = env
    plate, wall = _robot(scene, proc)
    paths = _paths(scene, proc, plate, wall)
    run = robot_sim.plan(scene, toolpath.tcps(scene)[0], paths)
    clear = robot_sim.Scan(scene, run, step=0.5).all()
    assert clear.done and clear.at(run.length) is not None
    block = scene.add(g.make_box((150, -150, 0), 400, 300, 300),
                      name="Block")
    scan = robot_sim.Scan(scene, run, step=0.5)
    assert scan.at(0.0) is None
    scan.all()
    spans = scan.spans()
    assert spans and block.id in scan.seen()
    assert all(a <= b for a, b, _ids in spans)


def test_the_timeline_goes_where_it_is_clicked(_qapp):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QWidget
    from blackbyrd3d.ui.run_timeline import RunTimeline
    vp = QWidget()
    vp.resize(800, 500)
    vp.show()
    bar = RunTimeline(vp)
    bar.set_run(10.0, [(0, 2, ""), (2, 8, "Path 01"), (8, 10, "")])
    bar.set_marks([(5.0, 5.0, "Path 01: out of reach")])
    asked = []
    bar.seek.connect(asked.append)
    track = bar.track
    track.resize(500, 24)

    def click(x):
        track.mousePressEvent(QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(x, 10), QPointF(x, 10),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))

    click(track.x_of(5.0) + 3)
    click(track.x_of(7.5))
    assert asked[0] == 5.0 and asked[1] == pytest.approx(7.5, abs=0.05)
    assert bar.y() + bar.height() < vp.height()
    vp.resize(400, 300)
    assert bar.width() <= 400
    bar.close_bar()


def test_red_marks_in_a_row_make_one_block(env):
    scene, *_, proc = env
    plate, wall = _robot(scene, proc, reach_x=900)
    paths = _paths(scene, proc, plate, wall)
    run = robot_sim.plan(scene, toolpath.tcps(scene)[0], paths)
    spans = run.missed_spans()
    assert spans and len(spans) <= len(paths) < len(run.missed())
    scan = robot_sim.Scan(scene, run, step=1.0)
    scan.found = [frozenset({"a"}), frozenset({"b"}), frozenset(),
                  frozenset({"a"})] + [frozenset()] * (len(scan.times) - 4)
    assert scan.spans()[0][2] == {"a", "b"} and len(scan.spans()) == 1
