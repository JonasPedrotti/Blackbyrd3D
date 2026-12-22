"""Inverse kinematics in Pose: Shift+drag pulls a part with the whole chain
before it."""

import numpy as np
import pytest

from blackbyrd3d.commands import joint as joint_cmd
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import joints
from blackbyrd3d.core.linkage import Linkage


def _arm(scene):
    """A locked foot, an upper arm and a forearm, both turning about z."""
    foot = scene.add(g.make_box((-5, -5, -10), 10, 10, 10), name="Foot")
    upper = scene.add(g.make_box((-2, -2, 0), 32, 4, 3), name="Upper")
    fore = scene.add(g.make_box((28, -2, 3), 32, 4, 3), name="Fore")
    scene.update(foot.id, locked=True)
    shoulder = joints.add(scene, joints.HINGE, upper.id, foot.id, (0, 0, 0),
                          (0, 0, 1))
    elbow = joints.add(scene, joints.HINGE, fore.id, upper.id, (30, 0, 0),
                       (0, 0, 1))
    return foot, upper, fore, shoulder, elbow


def _tip(scene, fore, m=None):
    p = np.array([58.0, 0.0, 4.5])
    if m is None:
        return p
    return m[:3, :3] @ p + m[:3, 3]


def test_a_point_is_pulled_to_a_target_by_every_joint(env):
    scene = env[0]
    _foot, _upper, fore, shoulder, elbow = _arm(scene)
    link = Linkage(scene, [fore.id])
    goal = np.array([30.0, 30.0, 4.5])
    assert link.pull(fore.id, _tip(scene, fore), goal, np.eye(3),
                     tries=200, budget=5.0)
    m = link.parts()[fore.id]
    assert np.allclose(_tip(scene, fore, m), goal, atol=1e-2)
    values = link.values()
    assert abs(values[shoulder.id]) > 1 and abs(values[elbow.id]) > 1


def test_out_of_reach_it_stops_as_near_as_it_gets(env):
    scene = env[0]
    _foot, _upper, fore, *_joints = _arm(scene)
    link = Linkage(scene, [fore.id])
    goal = np.array([0.0, 200.0, 4.5])
    link.pull(fore.id, _tip(scene, fore), goal, np.eye(3), tries=200,
              budget=5.0)
    got = _tip(scene, fore, link.parts()[fore.id])
    assert np.linalg.norm(got[:2]) == pytest.approx(58.0, abs=0.5)
    assert got[1] > 55.0


def test_limits_hold_while_it_is_pulled(env):
    scene = env[0]
    _foot, _upper, fore, shoulder, elbow = _arm(scene)
    joints.change(scene, elbow.id, low=-20.0, high=20.0)
    link = Linkage(scene, [fore.id])
    link.pull(fore.id, _tip(scene, fore), np.array([10.0, 20.0, 4.5]),
              np.eye(3), tries=200, budget=5.0)
    assert -20.0 - 1e-6 <= link.values()[elbow.id] <= 20.0 + 1e-6


def test_the_parts_of_one_body_move_by_one_matrix(env):
    # the viewport draws what shares a matrix in one go
    scene = env[0]
    _foot, _upper, fore, _shoulder, elbow = _arm(scene)
    pin = scene.add(g.make_box((50, -1, 6), 2, 2, 4), name="Pin")
    scene.update_many([fore.id, pin.id], group_id="fore")
    done = joints.reach(scene, elbow, 30.0)
    assert done.parts[fore.id] is done.parts[pin.id]
    assert not np.allclose(done.parts[fore.id], np.eye(4))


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


def test_shift_drag_in_pose_brings_the_tip_along(window, monkeypatch):
    scene, pane = window.scene, window.viewport
    _foot, _upper, fore, shoulder, elbow = _arm(scene)
    pane.zoom_extents()

    def px(p):
        x, y, _w = pane.camera.project(np.array([p], float), pane.width(),
                                       pane.height())[0]
        return float(x), float(y)

    monkeypatch.setattr(joint_cmd, "_shift_held", lambda: True)
    window.run_command("pose")
    hand = window.processor.request.hand
    assert hand.grab(pane, *px((58, 0, 6)))
    goal = (35.0, 30.0, 6.0)
    for k in np.linspace(0.1, 1.0, 10):
        hand.drag(pane, *px(np.add((58, 0, 6), k * np.subtract(goal,
                                                              (58, 0, 6)))))
    hand.drop()
    window.processor.provide_text("")
    assert not window.processor.busy
    joints.follow(scene)
    lo, hi = scene.get(fore.id).bbox()
    tip = max((np.array([x, y]) for x in (lo[0], hi[0])
               for y in (lo[1], hi[1])),
              key=lambda q: np.linalg.norm(q - goal[:2]) * -1)
    assert np.linalg.norm(tip - goal[:2]) < 4.0
    assert abs(joints.find(scene, shoulder.id).value()) > 1
    assert abs(joints.find(scene, elbow.id).value()) > 5
    window.history.undo()
    joints.follow(scene)
    assert joints.find(scene, shoulder.id).value() == pytest.approx(
        0.0, abs=1e-6)


def test_chain_pulls_the_whole_chain_without_shift(window, monkeypatch):
    scene, pane = window.scene, window.viewport
    _foot, _upper, fore, shoulder, elbow = _arm(scene)
    pane.zoom_extents()
    monkeypatch.setattr(joint_cmd, "_shift_held", lambda: False)
    window.run_command("pose Chain")
    assert "whole chain follows" in window.processor.request.prompt
    hand = window.processor.request.hand
    x, y, _w = pane.camera.project(np.array([(58.0, 0.0, 6.0)]), pane.width(),
                                   pane.height())[0]
    assert hand.grab(pane, float(x), float(y))
    assert hand._chain is not None
    hand.drop()
    window.processor.provide_text("Joint")
    hand = window.processor.request.hand
    assert hand.grab(pane, float(x), float(y))
    assert hand._chain is None


def test_a_right_click_on_pose_in_the_panel_pulls_the_chain(window):
    _arm(window.scene)
    panel = window.joints_panel
    panel.refresh()
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QPushButton
    pose = next(w for w in panel.findChildren(QPushButton)
                if w.toolTip().startswith("Drag parts on their joints"))
    pose.customContextMenuRequested.emit(QPoint(1, 1))
    assert window.processor.active.name == "pose"
    assert window.processor.request.hand.chain
