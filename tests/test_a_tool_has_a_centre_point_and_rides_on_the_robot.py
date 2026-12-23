"""Tool marks the point a tool works at, its tool centre point: a line up
the tool's axis from the tip, or beyond it by the working distance. The
axis comes from the round opening at the tip, or from a second click, and
the tool and its TCP go into the group of the robot part it is mounted on,
so they move along with it."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import toolpath
from blackbyrd3d.core.scene import outer_group


def _nozzle(scene):
    """A nozzle standing on a flange, its tip at z=0, its axis up z."""
    flange = scene.add(g.make_cylinder((0, 0, 50), 20, 5),
                       group_id="link6")
    nozzle = scene.add(g.make_cylinder((0, 0, 0), 5, 50))
    return flange, nozzle


def _make_tool(proc, nozzle, standoff, mount=None):
    proc.run("tool")
    proc.click_object(nozzle.id)
    proc.finish_selection()
    proc.provide((0, 0, 0))
    proc.provide_text(str(standoff))
    if mount is not None:
        proc.click_object(mount.id)
    proc.finish_selection()


def test_the_tcp_lies_beyond_the_tip_and_points_out_of_it(env):
    scene, *_, proc = env
    _flange, nozzle = _nozzle(scene)
    _make_tool(proc, nozzle, 12)
    (tcp,) = toolpath.tcps(scene)
    at, beam = toolpath.tcp_of(tcp)
    assert at == pytest.approx((0, 0, -12))
    assert beam == pytest.approx((0, 0, -1))
    assert scene.layers.get(tcp.layer_id).name == toolpath.TOOLS_LAYER


def test_the_tool_and_its_tcp_join_the_robot_part(env):
    scene, *_, proc = env
    flange, nozzle = _nozzle(scene)
    _make_tool(proc, nozzle, 0, mount=flange)
    (tcp,) = toolpath.tcps(scene)
    for o in (tcp, scene.get(nozzle.id)):
        assert outer_group(o.group_id) == "link6"


def test_without_a_mount_the_tool_and_its_tcp_are_one_group(env):
    scene, *_, proc = env
    _flange, nozzle = _nozzle(scene)
    _make_tool(proc, nozzle, 0)
    (tcp,) = toolpath.tcps(scene)
    assert outer_group(tcp.group_id) == outer_group(
        scene.get(nozzle.id).group_id) != "link6"


def test_the_ring_stands_at_the_top_as_on_a_path(env):
    scene, *_, proc = env
    _flange, nozzle = _nozzle(scene)
    _make_tool(proc, nozzle, 5)
    (tcp,) = toolpath.tcps(scene)
    ring = toolpath.tcp_ring(tcp)
    assert np.allclose(ring[:, 2], -5 + toolpath.TOOL_LENGTH)


def test_a_tool_with_no_round_tip_asks_for_its_axis(env):
    scene, *_, proc = env
    block = scene.add(g.make_box((-5, -5, 0), 10, 10, 40))
    proc.run("tool")
    proc.click_object(block.id)
    proc.finish_selection()
    proc.provide((0, 0, 0))
    proc.provide((0, 0, 30))
    proc.provide_text("4")
    proc.finish_selection()
    at, beam = toolpath.tcp_of(toolpath.tcps(scene)[0])
    assert at == pytest.approx((0, 0, -4))
    assert beam == pytest.approx((0, 0, -1))
