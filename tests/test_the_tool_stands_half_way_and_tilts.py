"""ToolAngle: the tool points half way between the faces that meet at a
path, the lead angle tips it along the path and the tilt angle leans it
to one side; the angles are kept on the path."""

import math

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import toolpath


def _corner():
    """A plate with a wall standing on it along x: the path runs at y=10,
    z=5 with the air above the plate and in front of the wall."""
    plate = g.make_box((0, 0, 0), 40, 40, 5)
    wall = g.make_box((0, 10, 5), 40, 5, 20)
    path = g.make_line((5, 10, 5), (35, 10, 5))
    return plate, wall, path


def test_the_head_points_half_way_between_the_faces():
    plate, wall, path = _corner()
    for at, tangent, way in toolpath.ways(path, [plate, wall]):
        assert way == pytest.approx(np.array([0, -1, 1]) / math.sqrt(2),
                                    abs=0.05)


def test_a_seam_on_one_face_points_straight_off_it():
    plate = g.make_box((0, 0, 0), 40, 40, 5)
    line = g.make_line((5, 20, 5), (35, 20, 5))
    for _at, _t, way in toolpath.ways(line, [plate]):
        assert way == pytest.approx((0, 0, 1), abs=0.05)


def test_lead_pushes_and_tilt_leans_right():
    tangent, way = np.array([1.0, 0, 0]), np.array([0, 0, 1.0])
    pushed = toolpath.tool_axis(tangent, way, 10, 0)
    assert pushed[0] == pytest.approx(-math.sin(math.radians(10)))
    assert toolpath.tool_axis(tangent, way, -10, 0)[0] > 0
    leant = toolpath.tool_axis(tangent, way, 0, 20)
    right = np.cross(tangent, way)
    assert np.dot(leant, right) == pytest.approx(math.sin(math.radians(20)))


def test_weldangle_keeps_the_angles_on_the_seam(env):
    scene, sel, _, _, proc = env
    plate, wall, path = _corner()
    scene.add(plate)
    scene.add(wall)
    line = scene.add(path)
    sel.set([line.id])
    proc.run("path")
    proc.provide_text("")
    assert toolpath.angles(scene.get(line.id)) == (toolpath.LEAD, toolpath.TILT)
    sel.set([line.id])
    proc.run("toolangle")
    assert proc.preview_for(12.0) is not None
    proc.provide_form({"lead": -5.0, "tilt": 3.0})
    assert not proc.busy
    assert toolpath.angles(scene.get(line.id)) == (-5.0, 3.0)


def test_where_the_parts_end_flush_with_the_seam_its_ends_point_half_way():
    plate, wall, _seam = _corner()
    full = g.make_line((0, 10, 5), (40, 10, 5))
    along = toolpath.ways(full, [plate, wall])
    for _at, _t, way in (along[0], along[-1]):
        assert way == pytest.approx(np.array([0, -1, 1]) / math.sqrt(2),
                                    abs=0.05)


def test_a_curve_picked_for_weldangle_becomes_a_seam(env):
    scene, sel, _, _, proc = env
    plate, wall, path = _corner()
    scene.add(plate)
    scene.add(wall)
    line = scene.add(path)
    proc.run("toolangle")
    proc.click_object(line.id)
    proc.finish_selection()
    proc.provide_form({"lead": 8.0, "tilt": 0.0})
    assert toolpath.is_path(scene.get(line.id))
    assert toolpath.angles(scene.get(line.id)) == (8.0, 0.0)


def test_weldangle_offers_only_curves_when_parts_overlap(env):
    scene, _, _, _, proc = env
    plate, wall, path = _corner()
    solid = scene.add(plate)
    scene.add(wall)
    line = scene.add(path)
    assert proc.accepts_object(solid.id)
    proc.run("toolangle")
    assert proc.accepts_object(line.id)
    assert not proc.accepts_object(solid.id)
