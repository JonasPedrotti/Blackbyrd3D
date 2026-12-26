"""Gear: one joint drives another at a ratio, whichever of the two moves."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import joints


def _gears(scene, big_at=30.0, big=20.0):
    """A small wheel and a big one on a frame, each on its own hinge."""
    frame = scene.add(g.make_box((-10, -25, -5), 70, 50, 5))
    small = scene.add(g.make_cylinder((0, 0, 0), 10, 3))
    large = scene.add(g.make_cylinder((big_at, 0, 0), big, 3))
    one = joints.add(scene, joints.HINGE, small.id, frame.id, (0, 0, 0),
                     (0, 0, 1))
    two = joints.add(scene, joints.HINGE, large.id, frame.id,
                     (big_at, 0, 0), (0, 0, 1))
    return frame, small, large, one, two


def _now(scene, joint):
    return joints.find(scene, joint.id)


def test_the_ratio_is_read_off_the_wheels(env):
    scene = env[0]
    *_parts, one, two = _gears(scene)
    assert joints.suggested_ratio(scene, two, one) == pytest.approx(-0.5)
    assert joints.suggested_ratio(scene, one, two) == pytest.approx(-2.0)


def test_a_wheel_inside_a_ring_turns_the_same_way(env):
    scene = env[0]
    *_parts, one, two = _gears(scene, big_at=10.0)
    assert joints.suggested_ratio(scene, two, one) == pytest.approx(0.5)


def test_either_wheel_turns_the_other(env):
    scene = env[0]
    frame, _small, _large, one, two = _gears(scene)
    joints.couple(scene, two.id, one.id, -0.5)
    joints.set_value(scene, _now(scene, one), 90.0)
    assert _now(scene, two).value() == pytest.approx(-45.0)
    joints.set_value(scene, _now(scene, two), 30.0)
    assert _now(scene, one).value() == pytest.approx(-60.0)
    assert scene.get(frame.id).bbox()[0] == pytest.approx((-10, -25, -5),
                                                          abs=1e-6)


def test_a_limit_of_one_stops_the_other(env):
    scene = env[0]
    *_parts, one, two = _gears(scene)
    joints.couple(scene, two.id, one.id, -0.5)
    joints.change(scene, two.id, low=-20.0)
    done = joints.set_value(scene, _now(scene, one), 90.0)
    assert done.short and done.blocker.id == two.id
    assert _now(scene, one).value() == pytest.approx(40.0, abs=1e-4)


def test_a_pinion_drives_its_rack_by_its_rim(env):
    scene = env[0]
    frame, _small, _large, one, _two = _gears(scene)
    rack = scene.add(g.make_box((-20, -14, 0), 40, 4, 3))
    slide = joints.add(scene, joints.SLIDER, rack.id, frame.id, (0, -12, 0),
                       (1, 0, 0))
    ratio = joints.suggested_ratio(scene, slide, one)
    # the rim below the axis goes +x as the wheel turns about +z
    assert ratio == pytest.approx(np.radians(1.0) * 10.0)
    joints.couple(scene, slide.id, one.id, ratio)
    joints.set_value(scene, _now(scene, slide), 2 * np.pi * 10.0)
    assert _now(scene, one).value() == pytest.approx(0.0, abs=1e-6) or (
        abs(abs(_now(scene, one).value()) - 360.0) < 1e-6)
    joints.set_value(scene, _now(scene, one), 90.0)
    assert _now(scene, slide).value() == pytest.approx(
        2 * np.pi * 10.0 + np.pi * 5.0)


def test_parts_only_geared_together_each_keep_their_frame(env):
    scene = env[0]
    left = scene.add(g.make_box((-10, -10, -5), 20, 20, 5))
    right = scene.add(g.make_box((100, -10, -5), 20, 20, 5))
    a = scene.add(g.make_cylinder((0, 0, 0), 5, 3))
    b = scene.add(g.make_cylinder((110, 0, 0), 5, 3))
    one = joints.add(scene, joints.HINGE, a.id, left.id, (0, 0, 0),
                     (0, 0, 1))
    two = joints.add(scene, joints.HINGE, b.id, right.id, (110, 0, 0),
                     (0, 0, 1))
    joints.couple(scene, two.id, one.id, 2.0)
    joints.set_value(scene, _now(scene, one), 20.0)
    assert _now(scene, two).value() == pytest.approx(40.0)
    for frame, x in ((left, -10), (right, 100)):
        assert scene.get(frame.id).bbox()[0][0] == pytest.approx(x, abs=1e-6)


def test_a_wheel_dragged_finds_its_joint(env):
    scene = env[0]
    _frame, _small, large, one, two = _gears(scene)
    joints.couple(scene, two.id, one.id, -0.5)
    assert joints.joint_of(scene, large.id).id == two.id


def test_removing_the_driver_lets_the_other_go(env):
    scene = env[0]
    *_parts, one, two = _gears(scene)
    joints.couple(scene, two.id, one.id, -0.5)
    joints.remove(scene, one.id)
    assert _now(scene, two).drive is None


def test_gears_are_saved_and_imported_at_scale(env, tmp_path):
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio import native
    scene = env[0]
    frame, _small, _large, one, two = _gears(scene)
    rack = scene.add(g.make_box((-20, -14, 0), 40, 4, 3))
    slide = joints.add(scene, joints.SLIDER, rack.id, frame.id, (0, -12, 0),
                       (1, 0, 0))
    joints.couple(scene, two.id, one.id, -0.5)
    joints.couple(scene, slide.id, one.id, 0.2)
    path = str(tmp_path / "gears.byrd")
    native.save_scene(scene, path)
    opened = Scene()
    native.load_scene(opened, path)
    assert [j.drive for j in opened.joints] == [
        None, (one.id, -0.5), (one.id, 0.2)]
    other = Scene()
    other.units = "cm"
    native.merge_scene(other, path)
    first, second, third = other.joints
    assert second.drive == (first.id, pytest.approx(-0.5))
    assert third.drive == (first.id, pytest.approx(0.02))


def test_gear_couples_two_clicked_parts(env):
    scene, _sel, _hist, _ctx, proc = env
    _frame, small, large, one, two = _gears(scene)
    proc.run("gear")
    proc.click_object(small.id)
    proc.click_object(large.id)
    assert "turns 0.5 times as far as Hinge 01, the other way" in (
        proc.prompt_text())
    proc.provide_text("Reverse")
    proc.provide_text("")
    assert not proc.busy
    assert _now(scene, two).drive == (one.id, pytest.approx(0.5))


def test_a_typed_ratio_and_a_rack_length_per_turn(env):
    scene, _sel, _hist, _ctx, proc = env
    frame, small, _large, one, _two = _gears(scene)
    rack = scene.add(g.make_box((-20, -14, 0), 40, 4, 3))
    slide = joints.add(scene, joints.SLIDER, rack.id, frame.id, (0, -12, 0),
                       (1, 0, 0))
    proc.run("gear")
    proc.click_object(small.id)
    proc.click_object(rack.id)
    assert "per turn of Hinge 01" in proc.prompt_text()
    proc.provide_text("90")
    proc.provide_text("")
    assert not proc.busy
    assert _now(scene, slide).drive == (one.id, pytest.approx(0.25))


def test_a_circle_of_drivers_is_refused(env):
    scene, _sel, _hist, _ctx, proc = env
    _frame, small, large, one, two = _gears(scene)
    joints.couple(scene, two.id, one.id, -0.5)
    proc.run("gear")
    proc.click_object(large.id)
    proc.click_object(small.id)
    assert proc.busy and _now(scene, one).drive is None
    proc.cancel()


def test_undo_takes_a_gear_back(env):
    scene, _sel, history, _ctx, proc = env
    _frame, small, large, _one, two = _gears(scene)
    proc.run("gear")
    proc.click_object(small.id)
    proc.click_object(large.id)
    proc.provide_text("")
    assert _now(scene, two).drive is not None
    history.undo()
    assert _now(scene, two).drive is None


@pytest.fixture
def window(tmp_path, monkeypatch):
    from blackbyrd3d.app import MainWindow
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "as"))
    w = MainWindow()
    w.show()
    try:
        yield w
    finally:
        w.processor.cancel()
        w.mark_saved()
        w.close()


def test_the_panel_says_what_drives_a_joint_and_unlinks_it(window):
    scene = window.scene
    *_parts, one, two = _gears(scene)
    joints.couple(scene, two.id, one.id, -0.5)
    panel = window.joints_panel
    panel.refresh()
    row = panel.rows[two.id]
    assert not row.gear.isHidden()
    assert row.gear_text.text() == ("Turns 0.5 times as far as Hinge 01, "
                                    "the other way")
    assert panel.rows[one.id].gear.isHidden()
    panel.set_value(_now(scene, one), 60.0)
    assert _now(scene, two).value() == pytest.approx(-30.0)
    row._unlink()
    assert _now(scene, two).drive is None and row.gear.isHidden()


def test_the_ratio_is_typed_in_the_panel(window):
    scene = window.scene
    frame, _small, _large, one, two = _gears(scene)
    rack = scene.add(g.make_box((-20, -14, 0), 40, 4, 3))
    slide = joints.add(scene, joints.SLIDER, rack.id, frame.id, (0, -12, 0),
                       (1, 0, 0))
    joints.couple(scene, two.id, one.id, -0.5)
    joints.couple(scene, slide.id, one.id, 0.25)
    panel = window.joints_panel
    panel.refresh()
    row = panel.rows[two.id]
    assert (row.ratio_label.text(), row.ratio.text()) == ("Ratio", "-0.5")
    row.ratio.setText("2")
    row._ratio_typed()
    assert _now(scene, two).drive == (one.id, 2.0)
    assert "2 times as far as Hinge 01, the same way" in (
        panel.rows[two.id].gear_text.text())
    row.ratio.setText("nonsense")
    row._ratio_typed()
    assert row.ratio.text() == "2" and _now(scene, two).drive[1] == 2.0
    rack_row = panel.rows[slide.id]
    assert rack_row.ratio_label.text() == "Per turn"
    rack_row.ratio.setText("180")
    rack_row._ratio_typed()
    assert _now(scene, slide).drive[1] == pytest.approx(0.5)


def test_the_panel_marks_parts_that_run_into_each_other(window):
    scene, sel = window.scene, window.selection
    post = scene.add(g.make_box((-5, -5, -10), 10, 10, 30), name="Post")
    door = scene.add(g.make_box((-2, -2, 0), 30, 4, 3), name="Door")
    wall = scene.add(g.make_box((-20, 15, 0), 40, 5, 10), name="Wall")
    hinge = joints.add(scene, joints.HINGE, door.id, post.id, (0, 0, 0),
                       (0, 0, 1))
    panel = window.joints_panel
    panel.refresh()
    panel.set_value(_now(scene, hinge), 90.0)
    from PySide6.QtTest import QTest
    for _ in range(100):
        if getattr(sel, "clashes", None):
            break
        QTest.qWait(50)
    assert sel.clashes == {door.id, wall.id}
    scene.move([wall.id], (0, 50, 0))
    panel.refresh()
    assert not getattr(sel, "clashes", None)
