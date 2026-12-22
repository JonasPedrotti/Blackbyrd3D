"""Motors: a joint that runs at a speed or follows a function, and Play."""

import math

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import joints
from blackbyrd3d.core.motion import formula, value_at


def _arm(scene, kind=joints.HINGE):
    base = scene.add(g.make_box((-5, -5, -10), 10, 10, 10), name="Base")
    arm = scene.add(g.make_box((-2, -2, 0), 30, 4, 3), name="Arm")
    axis = (0, 0, 1) if kind == joints.HINGE else (1, 0, 0)
    return joints.add(scene, kind, arm.id, base.id, (0, 0, 0), axis)


def _now(scene, joint):
    joints.follow(scene)
    return joints.find(scene, joint.id)


def test_a_formula_reads_degrees_and_nothing_else():
    assert formula("30*sin(360*t)")(0.25) == pytest.approx(30.0)
    assert formula("2^3 + t")(1) == pytest.approx(9.0)
    assert math.isnan(formula("sqrt(t)")(-1))
    for wrong in ("__import__('os')", "t.real", "open('x')", "lambda: 1",
                  "[1]", "1 +"):
        with pytest.raises(ValueError):
            formula(wrong)


def test_a_speed_swings_between_both_limits(env):
    scene = env[0]
    joint = _arm(scene)
    joints.change(scene, joint.id, low=-10.0, high=20.0, motor=(10.0, ""))
    joint = _now(scene, joint)
    assert [value_at(joint, 0.0, t) for t in (1, 2, 3, 5, 8)] == \
        pytest.approx([10.0, 20.0, 10.0, -10.0, 20.0])
    joints.change(scene, joint.id, low=None, motor=(10.0, ""))
    assert value_at(_now(scene, joint), 0.0, 5) == pytest.approx(20.0)
    joints.change(scene, joint.id, low=None, high=None)
    assert value_at(_now(scene, joint), 5.0, 100) == pytest.approx(1005.0)


def test_a_function_goes_before_the_speed_and_keeps_the_limits(env):
    scene = env[0]
    joint = _arm(scene)
    joints.change(scene, joint.id, high=25.0, motor=(10.0, "30*sin(360*t)"))
    joint = _now(scene, joint)
    assert value_at(joint, 0.0, 0.25) == pytest.approx(25.0)
    assert value_at(joint, 0.0, 0.75) == pytest.approx(-30.0)


def test_play_goes_to_a_typed_second_and_esc_puts_it_back(env):
    scene, _sel, _hist, _ctx, proc = env
    joint = _arm(scene)
    joints.change(scene, joint.id, motor=(45.0, ""))
    proc.run("play")
    proc.provide_text("2")
    assert _now(scene, joint).value() == pytest.approx(90.0)
    proc.provide_text("Restart")
    assert _now(scene, joint).value() == pytest.approx(0.0, abs=1e-9)
    proc.provide_text("1")
    proc.cancel()
    assert _now(scene, joint).value() == pytest.approx(0.0, abs=1e-9)
    proc.run("play")
    proc.provide_text("1")
    proc.provide_text("")
    assert not proc.busy
    assert _now(scene, joint).value() == pytest.approx(45.0)


def test_a_motor_turns_what_is_geared_to_it(env):
    scene, _sel, _hist, _ctx, proc = env
    frame = scene.add(g.make_box((-10, -25, -5), 70, 50, 5))
    small = scene.add(g.make_cylinder((0, 0, 0), 10, 3))
    large = scene.add(g.make_cylinder((30, 0, 0), 20, 3))
    one = joints.add(scene, joints.HINGE, small.id, frame.id, (0, 0, 0),
                     (0, 0, 1))
    two = joints.add(scene, joints.HINGE, large.id, frame.id, (30, 0, 0),
                     (0, 0, 1))
    joints.couple(scene, two.id, one.id, -0.5)
    joints.change(scene, one.id, motor=(0.0, "40*t"))
    proc.run("play")
    proc.provide_text("2")
    proc.provide_text("")
    assert _now(scene, one).value() == pytest.approx(80.0)
    assert _now(scene, two).value() == pytest.approx(-40.0)


def test_without_motors_play_says_how_to_get_one(env):
    scene, _sel, _hist, ctx, proc = env
    said = []
    ctx.add_echo_listener(said.append)
    _arm(scene)
    proc.run("play")
    assert not proc.busy and "Speed or Function" in said[-1]


def test_motors_are_saved_and_scaled(env, tmp_path):
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio import native
    scene = env[0]
    slide = _arm(scene, joints.SLIDER)
    joints.change(scene, slide.id, motor=(5.0, "3*t"))
    path = str(tmp_path / "motor.byrd")
    native.save_scene(scene, path)
    opened = Scene()
    native.load_scene(opened, path)
    assert opened.joints[0].motor == (5.0, "3*t")
    other = Scene()
    other.units = "cm"
    native.merge_scene(other, path)
    assert other.joints[0].motor == (pytest.approx(0.5), "3*t")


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


def _pick(row, mode):
    row.mode.setCurrentText(mode)
    row._mode_picked()


def _type(row, text):
    row.drive_by.setText(text)
    row._motor_typed()


def test_the_panel_sets_one_motor_at_a_time(window):
    scene = window.scene
    joint = _arm(scene)
    panel = window.joints_panel
    panel.refresh()
    row = panel.rows[joint.id]
    assert row.mode.currentText() == "Off" and row.drive_by.isHidden()
    _pick(row, "Speed")
    assert not row.drive_by.isHidden() and _now(scene, joint).motor is None
    _type(row, "30")
    assert _now(scene, joint).motor == (30.0, "")
    assert row.drive_by.text() == "30.0\u00b0/s"
    _pick(row, "Function")
    assert row.drive_by.text() == ""
    assert _now(scene, joint).motor == (30.0, "")     # until one is typed
    _type(row, "open('x')")
    assert _now(scene, joint).motor == (30.0, "")
    _type(row, "60*sin(30*t)")
    assert _now(scene, joint).motor == (0.0, "60*sin(30*t)")
    assert row.mode.currentText() == "Function"
    _pick(row, "Off")
    assert _now(scene, joint).motor is None and row.drive_by.isHidden()


def test_play_runs_on_its_clock_in_the_app(window):
    from PySide6.QtTest import QTest
    scene = window.scene
    joint = _arm(scene)
    joints.change(scene, joint.id, motor=(90.0, ""))
    window.run_command("play")
    QTest.qWait(400)
    assert _now(scene, joint).value() > 10.0
    window.processor.provide_text("Pause")
    held = _now(scene, joint).value()
    QTest.qWait(200)
    assert _now(scene, joint).value() == pytest.approx(held)
    window.processor.provide_text("")
    assert not window.processor.busy


def test_the_play_button_turns_into_pause_while_it_runs(window):
    scene = window.scene
    joint = _arm(scene)
    joints.change(scene, joint.id, motor=(90.0, ""))
    panel = window.joints_panel
    button = panel.play_button
    panel._play()
    assert window.processor.active.name == "play"
    assert button.toolTip() == "Pause the motors"
    panel._play()
    assert button.toolTip() == "Play: run the motors"
    assert window.processor.active.name == "play"
    panel._play()
    assert button.toolTip() == "Pause the motors"
    window.processor.provide_text("")
    assert not window.processor.busy
    assert button.toolTip() == "Play: run the motors"
