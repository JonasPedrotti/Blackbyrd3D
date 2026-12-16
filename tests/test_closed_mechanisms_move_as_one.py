"""Parts whose joints lead round in a circle: every joint gives way."""

import math

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import joints
from blackbyrd3d.core.linkage import Linkage
from blackbyrd3d.core.scene import Scene


def _bar(scene, p, q, z=0.0):
    """A bar from one pin to the next."""
    (x1, y1), (x2, y2) = p, q
    length = math.hypot(x2 - x1, y2 - y1)
    bar = g.make_box((x1 - 1, y1 - 1, z), length + 2, 2, 2)
    return scene.add(g.rotate(bar, (x1, y1, 0), (0, 0, 1),
                              math.degrees(math.atan2(y2 - y1, x2 - x1))))


def _pin(scene, part, base, at, kind=joints.HINGE, axis=(0, 0, 1)):
    return joints.add(scene, kind, part.id, base.id, (*at, 0.0), axis)


A, B, C, D = (0.0, 0.0), (0.0, 20.0), (40.0, 35.0), (50.0, 0.0)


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


def _angles(scene):
    return [j.value() for j in joints.follow(scene)]


@pytest.mark.parametrize("lock", [True, False])
def test_a_crank_takes_the_rocker_along(lock):
    scene = Scene()
    ground, _crank, _rod, _rocker, made = _four_bar(scene, lock)
    stood = ground.shape
    for angle in (-40.0, 25.0, -170.0, -359.0, 0.0):
        done = joints.set_value(scene, joints.find(scene, made[0].id), angle)
        assert not done.short
        assert _whole(scene) == [None] * 4
        # the pins on the crank and the rocker are as far apart as ever
        a, d = math.radians(angle), math.radians(_angles(scene)[3])
        b = np.array([-20 * math.sin(a), 20 * math.cos(a)])
        c = np.array([50 - 10 * math.cos(d) - 35 * math.sin(d),
                      -10 * math.sin(d) + 35 * math.cos(d)])
        assert np.hypot(*(c - b)) == pytest.approx(
            math.hypot(40, 15), abs=1e-5)
    assert scene.get(ground.id).shape is stood
    assert _angles(scene) == pytest.approx([0.0] * 4, abs=1e-4)


def test_it_stops_where_it_can_go_no_further():
    scene = Scene()
    made = _four_bar(scene)[-1]
    done = joints.set_value(scene, joints.find(scene, made[3].id), 170.0)
    assert done.short and done.blocker is None and done.value < 100
    assert _whole(scene) == [None] * 4
    again = joints.set_value(scene, joints.find(scene, made[3].id), 170.0)
    assert again.value == pytest.approx(done.value, abs=0.05)


@pytest.mark.parametrize("far", [170.0, -170.0])
def test_from_the_end_of_its_swing_it_comes_back(far):
    scene = Scene()
    made = _four_bar(scene)[-1]
    rocker = made[3].id
    end = joints.set_value(scene, joints.find(scene, rocker), far).value
    for off in (10.0, 0.0, 10.0):
        to = end - math.copysign(off, far)
        done = joints.set_value(scene, joints.find(scene, rocker), to)
        assert done.value == pytest.approx(to, abs=1e-3)
        assert _whole(scene) == [None] * 4


def test_a_limit_anywhere_in_the_circle_holds_all_of_it():
    scene = Scene()
    made = _four_bar(scene)[-1]
    joints.change(scene, made[3].id, high=5.0, low=-5.0)
    crank = joints.find(scene, made[0].id)
    done = joints.set_value(scene, crank, 90.0)
    assert done.short and done.blocker.id == made[3].id
    assert abs(_angles(scene)[3]) == pytest.approx(5.0, abs=1e-4)
    assert _whole(scene) == [None] * 4


def _excavator(scene):
    """Boom on a chassis, lifted by a cylinder and its rod."""
    chassis = scene.add(g.make_box((-30, -10, -4), 60, 12, 2))
    scene.update(chassis.id, locked=True)
    boom = _bar(scene, (0, 0), (60, 30))
    foot, eye = (20.0, -5.0), (40.0, 20.0)
    way = np.subtract(eye, foot) / math.hypot(20, 25)
    half = tuple(np.add(foot, 18 * way))
    barrel = _bar(scene, foot, half, 4)
    rod = _bar(scene, tuple(np.add(foot, 10 * way)), eye, 8)
    lift = _pin(scene, boom, chassis, (0, 0))
    swing = _pin(scene, barrel, chassis, foot)
    stroke = _pin(scene, rod, barrel, foot, joints.SLIDER, (*way, 0.0))
    last = _pin(scene, rod, boom, eye)
    return boom, barrel, rod, (lift, swing, stroke, last)


def test_the_cylinder_lifts_the_boom_and_the_boom_the_cylinder():
    scene = Scene()
    _boom, _barrel, _rod, (lift, _swing, stroke, _last) = _excavator(scene)
    joints.set_value(scene, joints.find(scene, stroke.id), 10.0)
    up = _angles(scene)
    assert up[0] > 5 and up[2] == pytest.approx(10.0, abs=1e-5)
    # the law of cosines for the boom's pin, the foot and the eye
    foot, eye = math.hypot(20, 5), math.hypot(40, 20)
    between = math.atan2(20, 40) + math.atan2(5, 20) + math.radians(up[0])
    assert math.sqrt(foot ** 2 + eye ** 2 - 2 * foot * eye * math.cos(
        between)) == pytest.approx(math.hypot(20, 25) + 10, abs=1e-4)
    joints.set_value(scene, joints.find(scene, lift.id), 0.0)
    assert _angles(scene) == pytest.approx([0.0] * 4, abs=1e-4)
    joints.change(scene, stroke.id, low=-3.0, high=8.0)
    done = joints.set_value(scene, joints.find(scene, lift.id), 80.0)
    assert done.blocker.id == stroke.id
    assert _angles(scene)[2] == pytest.approx(8.0, abs=1e-5)


def test_what_hangs_on_a_mechanism_goes_along():
    scene = Scene()
    boom, _barrel, _rod, made = _excavator(scene)
    bucket = _bar(scene, (60, 30), (70, 20), 4)
    tip = _pin(scene, bucket, boom, (60, 30))
    joints.set_value(scene, joints.find(scene, made[2].id), 6.0)
    assert _whole(scene) == [None] * 5
    assert joints.find(scene, tip.id).value() == pytest.approx(0, abs=1e-6)
    before = boom = scene.get(boom.id).shape
    joints.set_value(scene, joints.find(scene, tip.id), 20.0)
    assert before is boom and _whole(scene) == [None] * 5


def test_three_hinges_in_a_triangle_hold_each_other():
    scene = Scene()
    ground = _bar(scene, (0, 0), (40, 0), -2)
    one, two = _bar(scene, (0, 0), (20, 30)), _bar(scene, (20, 30), (40, 0))
    made = [_pin(scene, one, ground, (0, 0)), _pin(scene, two, one, (20, 30)),
            _pin(scene, two, ground, (40, 0))]
    for joint in made:
        with pytest.raises(g.GeometryError, match="cannot move"):
            joints.set_value(scene, joints.find(scene, joint.id), 10.0)


def test_a_door_on_two_hinges_turns():
    scene = Scene()
    frame = scene.add(g.make_box((-10, 0, 0), 10, 10, 200))
    door = scene.add(g.make_box((0, 0, 0), 80, 4, 200))
    for z in (10, 190):
        joints.add(scene, joints.HINGE, door.id, frame.id, (0, 0, z),
                   (0, 0, 1))
    joints.set_value(scene, scene.joints[0], -70.0)
    assert _angles(scene) == pytest.approx([-70.0, -70.0], abs=1e-5)
    assert _whole(scene) == [None, None]


def test_far_from_the_origin_it_is_as_exact():
    scene = Scene()
    made = _four_bar(scene)[-1]
    scene.move([o.id for o in scene.all()], (2.6e6, 1.2e6, 400.0))
    joints.set_value(scene, joints.find(scene, made[0].id), -60.0)
    assert _whole(scene) == [None] * 4


def test_two_parts_come_together_to_close_the_circle():
    scene = Scene()
    ground = _bar(scene, A, D, -2)
    scene.update(ground.id, locked=True)
    crank, rod = _bar(scene, A, B), _bar(scene, B, (-30, 45), 2)
    rocker = _bar(scene, D, (80, 20.0))
    _pin(scene, crank, ground, A)
    _pin(scene, rod, crank, B)
    _pin(scene, rocker, ground, D)
    link = Linkage(scene, [rocker.id, rod.id], rod.id)
    up = (0, 0, 1)
    assert link.close(rocker.id, ((80, 20, 0), up), rod.id,
                      ((-30, 45, 0), up))
    parts = link.parts()
    joints.place(scene, parts)
    assert _whole(scene) == [None] * 3
    ends = [parts[i][:3, :3] @ p + parts[i][:3, 3] for i, p in (
        (rocker.id, (80, 20, 0)), (rod.id, (-30, 45, 0)))]
    assert np.allclose(*ends, atol=1e-5)
    far = _bar(scene, D, (51, 1.0))
    _pin(scene, far, ground, D)
    link = Linkage(scene, [far.id, rod.id], rod.id)
    assert not link.close(far.id, ((1000, 0, 0), up), rod.id,
                          ((-30, 45, 0), up))


def test_a_governor_turns_and_lifts():
    """Two arms, two links and a sleeve on a spindle: two ways to go."""
    scene = Scene()
    foot = scene.add(g.make_box((-10, -10, -10), 20, 20, 5))
    scene.update(foot.id, locked=True)
    spindle = scene.add(g.make_cylinder((0, 0, -5), 2, 65))
    sleeve = scene.add(g.make_cylinder((0, 0, 8), 5, 4))
    up, out = (0, 0, 1), (0, 1, 0)
    turn = joints.add(scene, joints.HINGE, spindle.id, foot.id, (0, 0, 0), up)
    lift = joints.add(scene, joints.SLIDER, sleeve.id, spindle.id,
                      (0, 0, 10), up)
    made = []
    for s in (1, -1):
        def rail(p, q):
            x, z = p[0] * s, p[1]
            dx, dz = (q[0] - p[0]) * s, q[1] - p[1]
            bar = g.make_box((x, -1 + 3 * s, z - 1), math.hypot(dx, dz), 2, 2)
            return scene.add(g.rotate(bar, (x, 0, z), (0, 1, 0),
                                      -math.degrees(math.atan2(dz, dx))))
        arm, link = rail((4, 50), (30, 24)), rail((20, 34), (4, 10))
        made.append(joints.add(scene, joints.HINGE, arm.id, spindle.id,
                               (4 * s, 0, 50), out))
        joints.add(scene, joints.HINGE, link.id, arm.id, (20 * s, 0, 34), out)
        joints.add(scene, joints.HINGE, link.id, sleeve.id, (4 * s, 0, 10),
                   out)
    joints.set_value(scene, joints.find(scene, lift.id), 8.0)
    joints.set_value(scene, joints.find(scene, turn.id), 50.0)
    assert _whole(scene) == [None] * 8
    assert joints.find(scene, lift.id).value() == pytest.approx(8, abs=1e-5)
    one, two = (joints.find(scene, j.id).value() for j in made)
    assert abs(one) > 3 and one == pytest.approx(-two, abs=1e-4)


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


def test_a_drag_takes_the_whole_circle_and_the_panel_along(window):
    scene, pane = window.scene, window.viewport
    _ground, crank, rod, rocker, made = _four_bar(scene)
    window.show_joints()
    pane.zoom_extents()

    def px(p):
        x, y, _w = pane.camera.project(np.array([p], float), pane.width(),
                                       pane.height())[0]
        return float(x), float(y)

    window.run_command("pose")
    hand = window.processor.request.hand
    assert hand.grab(pane, *px((0, 12, 2)))
    assert hand.joint.id == made[0].id
    for angle in range(5, 41, 5):
        a = math.radians(angle)
        hand.drag(pane, *px((12 * math.sin(a), 12 * math.cos(a), 2)))
    assert hand.value == pytest.approx(-40.0, abs=0.5)
    shown = window.selection.live_preview
    assert set(shown) == {crank.id, rod.id, rocker.id}
    row = window.joints_panel.rows[made[3].id]
    assert float(row.value.text()[:-1]) < -5
    stood = {i: scene.get(i).shape for i in shown}
    before = {i: m.copy() for i, m in shown.items()}
    hand.drop()
    for i, m in before.items():
        moved = g.apply_matrix(stood[i], m)
        assert np.allclose(scene.get(i).bbox(), g.bbox(moved), atol=1e-4)
    assert _whole(scene) == [None] * 4
    window.processor.cancel()
    assert _angles(scene) == pytest.approx([0.0] * 4, abs=1e-4)


def test_a_part_at_the_end_of_its_swing_can_be_dragged_back(window):
    scene, pane = window.scene, window.viewport
    _ground, _crank, _rod, _rocker, made = _four_bar(scene)
    rocker = made[3].id
    end = joints.set_value(scene, joints.find(scene, rocker), 170.0).value
    pane.zoom_extents()

    def at(angle):
        """The middle of the rocker when it is turned this far."""
        a = math.radians(angle)
        x, y = -5.0, 17.5
        p = (50 + x * math.cos(a) - y * math.sin(a),
             x * math.sin(a) + y * math.cos(a), 2.0)
        sx, sy, _w = pane.camera.project(np.array([p]), pane.width(),
                                         pane.height())[0]
        return float(sx), float(sy)

    window.run_command("pose")
    hand = window.processor.request.hand
    assert hand.grab(pane, *at(end))
    for angle in range(1, 21):
        hand.drag(pane, *at(end - angle))
    hand.drop()
    joints.follow(scene)
    assert joints.find(scene, rocker).value() == pytest.approx(
        end - 20, abs=0.5)
    window.processor.cancel()


def test_the_panel_slider_stops_with_the_mechanism(window):
    scene = window.scene
    made = _four_bar(scene)[-1]
    joints.change(scene, made[3].id, low=-5.0, high=5.0)
    window.show_joints()
    crank = joints.find(scene, made[0].id)
    done = window.joints_panel.preview(crank, 90.0)
    assert done.short and window.selection.joint_lit == made[3].id
    said = []
    window.ctx.echo = said.append
    window.joints_panel.set_value(crank, 90.0)
    assert "is at its limit" in said[-1]
    window.joints_panel.all_home()
    assert _angles(scene) == pytest.approx([0.0] * 4, abs=1e-4)
