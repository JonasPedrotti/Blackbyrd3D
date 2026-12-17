"""In Pose the SpaceMouse moves the part that was clicked."""

import math

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import joints
from blackbyrd3d.ui import spacemouse as sm

A, B, C, D = (0.0, 0.0), (0.0, 20.0), (40.0, 35.0), (50.0, 0.0)
ROLL, PUSH_RIGHT = (0, 0, 0, 0, 0, 350.0), (350.0, 0, 0, 0, 0, 0)


def _bar(scene, p, q, z=0.0):
    """A bar from one pin to the next."""
    (x1, y1), (x2, y2) = p, q
    length = math.hypot(x2 - x1, y2 - y1)
    bar = g.make_box((x1 - 1, y1 - 1, z), length + 2, 2, 2)
    return scene.add(g.rotate(bar, (x1, y1, 0), (0, 0, 1),
                              math.degrees(math.atan2(y2 - y1, x2 - x1))))


def _pin(scene, part, base, at, kind=joints.HINGE, axis=(0, 0, 1)):
    return joints.add(scene, kind, part.id, base.id, (*at, 0.0), axis)


def _four_bar(scene, lock=True):
    ground = _bar(scene, A, D, -2)
    scene.update(ground.id, locked=lock)
    crank, rod, rocker = (_bar(scene, A, B), _bar(scene, B, C, 2),
                          _bar(scene, C, D))
    made = [_pin(scene, crank, ground, A), _pin(scene, rod, crank, B),
            _pin(scene, rocker, rod, C), _pin(scene, rocker, ground, D)]
    return ground, crank, rod, rocker, made


def _whole(scene):
    joints.follow(scene)
    return [joints.problem(scene, j) for j in scene.joints]


@pytest.fixture
def window(tmp_path, monkeypatch):
    from blackbyrd3d.app import MainWindow
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "as"))
    from blackbyrd3d.ui import spacemouse_mac, spacemouse_win
    monkeypatch.setattr(spacemouse_win, "listen", lambda nav, hwnd=None: None)
    monkeypatch.setattr(spacemouse_mac, "listen", lambda nav: False)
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


def _pixel(pane, p):
    x, y, _w = pane.camera.project(np.array([p], float), pane.width(),
                                   pane.height())[0]
    return float(x), float(y)


def _arm(scene, kind=joints.HINGE, axis=(0, 0, 1)):
    base = scene.add(g.make_box((-10, -10, 0), 20, 20, 2))
    arm = scene.add(g.make_box((-2, -2, 2), 32, 4, 2))
    return base, arm, _pin(scene, arm, base, (0, 0), kind, axis)


def _pose(window, at):
    """Pose from the top, with the part at a point clicked."""
    window.run_command("top")
    pane = window.active_viewport
    pane.zoom_extents()
    window.run_command("pose")
    hand = window.processor.request.hand
    if at is not None:
        assert hand.grab(pane, *_pixel(pane, at))
        hand.drop()
    return pane, hand


def _push(window, held, ticks=10):
    nav = window.spacemouse
    nav.held = [float(v) for v in held]
    for _ in range(ticks):
        nav.move(0.016)


def _value(scene, joint):
    joints.follow(scene)
    return joints.find(scene, joint.id).value()


def test_turning_the_cap_turns_a_hinge_the_same_way(window):
    scene = window.scene
    _base, arm, joint = _arm(scene)
    pane, _hand = _pose(window, (25, 1, 4))
    assert _value(scene, joint) == pytest.approx(0.0, abs=1e-6)
    saw = pane.camera.state()
    _push(window, PUSH_RIGHT)
    assert not window.selection.live_preview
    _push(window, ROLL)
    assert pane.camera.state() == saw
    window.spacemouse._rest()
    nav = sm.object_motion(ROLL, window.cfg)
    free = sm.carry_step(nav, pane.camera, (0, 0, 0), 0.16, pane.height())
    turned = np.degrees(np.arctan2(free[1, 0], free[0, 0]))
    assert abs(turned) > 5
    assert _value(scene, joint) == pytest.approx(turned, abs=0.01)
    window.processor.provide_text("")
    assert _value(scene, joint) == pytest.approx(turned, abs=0.01)


def test_pushing_the_cap_slides_a_slider_to_its_limit(window):
    scene = window.scene
    _base, _part, joint = _arm(scene, joints.SLIDER, (1, 0, 0))
    joints.change(scene, joint.id, low=0.0, high=3.0)
    pane, _hand = _pose(window, (25, 1, 4))
    _push(window, ROLL)
    assert not window.selection.live_preview
    right = pane.camera.right_up()[0]
    way = PUSH_RIGHT if right[0] > 0.5 else (0, 350.0, 0, 0, 0, 0)
    _push(window, way, 200)
    window.spacemouse._rest()
    assert abs(_value(scene, joint)) == pytest.approx(3.0, abs=1e-6)


def test_the_view_keeps_the_puck_until_a_part_is_clicked(window):
    scene = window.scene
    _base, arm, joint = _arm(scene)
    pane, hand = _pose(window, None)
    for click in (None, (25, 1, 4)):
        if click is not None:               # taken, then beside it
            assert hand.grab(pane, *_pixel(pane, click))
            hand.drop()
            assert window.selection.joint_lit == joint.id
            assert not hand.grab(pane, 2, 2)
            assert window.selection.joint_lit is None
        saw = pane.camera.state()
        _push(window, PUSH_RIGHT)
        window.spacemouse._rest()
        assert pane.camera.state() != saw
        assert _value(scene, joint) == pytest.approx(0.0, abs=1e-6)
        pane.zoom_extents()
    # while the mouse drags a part the puck turns the view
    assert hand.grab(pane, *_pixel(pane, (25, 1, 4)))
    saw = pane.camera.state()
    _push(window, PUSH_RIGHT)
    assert pane.camera.state() != saw


def test_enter_keeps_and_escape_undoes_a_push_under_way(window):
    scene = window.scene
    _base, arm, joint = _arm(scene)
    _pose(window, (25, 1, 4))
    _push(window, ROLL)
    window.processor.provide_text("")
    turned = _value(scene, joint)
    assert abs(turned) > 5 and not window.processor.busy
    saw = window.active_viewport.camera.state()
    _push(window, ROLL)                     # not let go yet: no jump
    assert window.active_viewport.camera.state() == saw
    window.spacemouse._rest()
    _pose(window, np.array([25 * np.cos(np.radians(turned)),
                            25 * np.sin(np.radians(turned)), 4]))
    _push(window, ROLL)
    window.processor.cancel()
    window.spacemouse._rest()
    assert _value(scene, joint) == pytest.approx(turned, abs=1e-6)
    assert window.selection.live_preview is None
    assert window.selection.joint_lit is None


def test_it_moves_a_closed_mechanism_there_and_back(window):
    scene = window.scene
    made = _four_bar(scene)[-1]
    _pose(window, (0, 12, 2))
    _push(window, ROLL, 12)
    window.spacemouse._rest()
    there = _value(scene, made[0])
    assert abs(there) > 10 and _whole(scene) == [None] * 4
    _push(window, [-v for v in ROLL], 12)
    window.spacemouse._rest()
    assert _value(scene, made[0]) == pytest.approx(0.0, abs=0.1)
    assert _whole(scene) == [None] * 4


def _cylinder(scene):
    """A boom on a chassis with a cylinder under it."""
    chassis = scene.add(g.make_box((-30, -10, -4), 60, 12, 2))
    scene.update(chassis.id, locked=True)
    boom = _bar(scene, (0, 0), (60, 30))
    foot, eye = np.array([20.0, -5.0]), np.array([40.0, 20.0])
    way = (eye - foot) / math.dist(foot, eye)
    barrel = _bar(scene, foot, foot + 18 * way, 4)
    rod = _bar(scene, foot + 10 * way, eye, 8)
    _pin(scene, boom, chassis, (0, 0))
    _pin(scene, barrel, chassis, foot)
    stroke = _pin(scene, rod, barrel, foot, joints.SLIDER, (*way, 0.0))
    _pin(scene, rod, boom, eye)
    joints.change(scene, stroke.id, low=-4.0, high=6.0)
    return stroke, (*(foot + 5 * way), 6.0), (*(foot + 25 * way), 10.0)


@pytest.mark.parametrize("clicked, goes", [("barrel", -1), ("rod", 1)])
def test_a_cylinder_is_pushed_by_its_barrel_and_its_rod(window, clicked, goes):
    scene = window.scene
    stroke, barrel, rod = _cylinder(scene)
    pane, _hand = _pose(window, barrel if clicked == "barrel" else rod)
    assert pane.camera.right_up()[0] == pytest.approx((1, 0, 0), abs=1e-6)
    ends = {1: 6.0, -1: -4.0}
    for way in (1, -1, 1):
        _push(window, [way * v for v in PUSH_RIGHT], 150)
        window.spacemouse._rest()
        assert _value(scene, stroke) == pytest.approx(ends[way * goes],
                                                      abs=1e-5)
        assert _whole(scene) == [None] * 4


def test_switched_off_for_selections_it_stays_with_the_view(window):
    scene = window.scene
    _base, _part, joint = _arm(scene)
    window.cfg.set("spacemouse", "selection", False)
    pane, _hand = _pose(window, (25, 1, 4))
    saw = pane.camera.state()
    _push(window, PUSH_RIGHT)
    assert pane.camera.state() != saw
