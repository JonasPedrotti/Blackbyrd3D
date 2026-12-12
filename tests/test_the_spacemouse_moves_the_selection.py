"""With something selected, the SpaceMouse moves the selection.

As in Solid Edge: what is selected follows the puck, the view only when
nothing is. Each axis does to the selection what it does to the whole
model as a view move, so a part follows the hand the way the model does;
the panes draw it moved while the puck is held, and it is changed as one
undo step once the puck rests.
"""

from __future__ import annotations

import copy

import numpy as np

from blackbyrd3d.ui import spacemouse as sm_mod
from blackbyrd3d.ui.camera import Camera

from tests.test_spacemouse import win_sm  # noqa: F401  (the fixture)

_NAV = {"pan_x": 0.0, "pan_y": 0.0, "zoom": 0.0, "tilt": 0.0, "twist": 0.0,
        "roll": 0.0}
_POINTS = np.array([[3.0, -2.0, 4.0], [-5.0, 1.0, 2.0], [1.0, 6.0, -3.0]])


def _seen(camera, points):
    return np.asarray(camera.project(points, 800, 600), float)[:, :2]


def _moved(matrix, points):
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def _camera(elevation=0.4):
    cam = Camera()
    cam.elevation = elevation
    return cam


def test_tilt_turns_a_part_as_tilting_the_view_turns_the_model():
    cam = _camera()
    k = 0.05
    step = sm_mod.carry_step({**_NAV, "tilt": 0.6}, cam, cam.target, k, 600)
    view = copy.deepcopy(cam)
    view.orbit(0.0, 0.6 * sm_mod._ORBIT_PX * k)
    assert np.allclose(_seen(cam, _moved(step, _POINTS)),
                       _seen(view, _POINTS), atol=1e-6)


def test_twist_turns_a_part_as_twisting_the_view_turns_the_model():
    cam = _camera(elevation=0.0)
    k = 0.05
    step = sm_mod.carry_step({**_NAV, "twist": -0.8}, cam, cam.target, k,
                             600)
    view = copy.deepcopy(cam)
    view.orbit(-0.8 * sm_mod._ORBIT_PX * k, 0.0)
    assert np.allclose(_seen(cam, _moved(step, _POINTS)),
                       _seen(view, _POINTS), atol=1e-6)


def test_slide_and_lift_move_a_part_as_they_pan_the_model():
    cam = _camera()
    k = 0.05
    step = sm_mod.carry_step({**_NAV, "pan_x": 0.7, "pan_y": -0.4}, cam,
                             cam.target, k, 600)
    view = copy.deepcopy(cam)
    view.pan(0.7 * sm_mod._PAN_PX * k, 0.4 * sm_mod._PAN_PX * k, 600)
    assert np.allclose(_seen(cam, _moved(step, _POINTS)),
                       _seen(view, _POINTS), atol=1e-6)


def test_push_moves_a_part_away_and_roll_turns_it_about_the_sight_line():
    cam = _camera()
    eye = cam.position
    step = sm_mod.carry_step({**_NAV, "zoom": 1.0}, cam, cam.target, 0.05,
                             600)
    assert (np.linalg.norm(_moved(step, cam.target[None])[0] - eye)
            > np.linalg.norm(cam.target - eye))
    roll = sm_mod.carry_step({**_NAV, "roll": 1.0}, cam, cam.target, 0.05,
                             600)
    right, up = cam.right_up()
    sight = np.cross(up, right)
    assert np.allclose(roll[:3, :3] @ sight, sight)
    assert not np.allclose(roll[:3, :3] @ right, right)


def _selected_box(w):
    from blackbyrd3d.core import geometry as g
    box = w.scene.add(g.make_box((0, 0, 0), 2, 2, 2))
    w.selection.set([box.id])
    return box


def test_the_puck_carries_the_selection_and_lands_it_as_one_undo(win_sm):  # noqa: F811
    w, sm, _feed, _app = win_sm
    box = _selected_box(w)
    cam = w.viewport.camera
    view = (cam.azimuth, cam.elevation, cam.distance, cam.target.copy())
    sm._apply([300, 0, 0, 0, 0, 0], [])
    sm.move(0.1)
    sm.move(0.1)
    preview = w.selection.live_preview
    assert preview and box.id in preview
    assert abs(w.scene.get(box.id).bbox()[0][0]) < 1e-6, "not changed while held"
    assert not w.viewport.gumball.active(), "no gumball left behind"
    sm._rest()
    assert not w.selection.live_preview
    moved = w.scene.get(box.id).bbox()
    assert np.linalg.norm(np.asarray(moved[0]) - 0.0) > 0.1
    assert (cam.azimuth, cam.elevation, cam.distance) == view[:3]
    assert (cam.target == view[3]).all(), "the view stays where it was"
    w.history.undo()
    assert np.allclose(w.scene.get(box.id).bbox()[0], (0, 0, 0), atol=1e-6)


def test_with_nothing_selected_or_the_mode_off_the_puck_moves_the_view(win_sm):  # noqa: F811
    w, sm, _feed, _app = win_sm
    box = _selected_box(w)
    w.selection.set([])
    cam = w.viewport.camera
    target = cam.target.copy()
    sm._apply([300, 0, 0, 0, 0, 0], [])
    sm.move(0.1)
    sm._rest()
    assert not (cam.target == target).all()

    w.selection.set([box.id])
    w.cfg.set("spacemouse", "selection", False)
    target = cam.target.copy()
    sm._apply([300, 0, 0, 0, 0, 0], [])
    sm.move(0.1)
    sm._rest()
    assert not (cam.target == target).all()
    assert np.allclose(w.scene.get(box.id).bbox()[0], (0, 0, 0), atol=1e-6)


def test_a_turn_about_the_pivot_keeps_the_part_rigid(win_sm):  # noqa: F811
    w, sm, _feed, _app = win_sm
    box = _selected_box(w)
    sm._apply([0, 0, 0, 0, 350, 0], [])
    for _ in range(60):
        sm.move(0.05)
    sm._rest()
    after = w.scene.get(box.id).bbox()
    middle = (np.asarray(after[0]) + np.asarray(after[1])) / 2
    assert np.allclose(middle, (1, 1, 1), atol=1e-3), "turned about its middle"
    from blackbyrd3d.core import geometry as g
    assert abs(g.volume(w.scene.get(box.id).shape) - 8.0) < 1e-6


def test_spacemousemode_switches_it(win_sm):  # noqa: F811
    w, _sm, _feed, _app = win_sm
    assert sm_mod.moves_selection(w.cfg)
    w.run_command("spacemousemode")
    assert not sm_mod.moves_selection(w.cfg)
    w.run_command("spacemousemode")
    assert sm_mod.moves_selection(w.cfg)
