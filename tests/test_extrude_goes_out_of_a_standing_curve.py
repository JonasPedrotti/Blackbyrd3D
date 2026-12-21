"""Extrude pushed a standing curve up within its own plane. It goes out along
the curve's own normal, and Direction sets any other way."""

import pytest

from blackbyrd3d.commands.base import PointReq
from blackbyrd3d.core import geometry as g


def _start(proc, *objs):
    proc.run("extrude")
    for o in objs:
        proc.click_object(o.id)
    proc.finish_selection()


def _size(shape):
    lo, hi = g.bbox(shape)
    return [b - a for a, b in zip(lo, hi)]


def _arch(at=(0, 0, 0), back=False):
    x, y, z = at
    pts = [(x, y, z), (x, y + 5, z + 5), (x, y + 10, z)]
    return g.make_polyline(pts[::-1] if back else pts)


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("at", [(0, 0, 0), (683873, 5140944, 1405)])
def test_a_standing_curve_goes_sideways(env, at, back):
    scene, _sel, _hist, _ctx, proc = env
    _start(proc, scene.add(_arch(at, back)))
    proc.provide_text("3")
    made = scene.all()[-1]
    assert made.kind == "surface"
    assert _size(made.shape) == pytest.approx([3, 10, 5], abs=1e-5)
    assert g.bbox(made.shape)[1][0] == pytest.approx(at[0] + 3, abs=1e-5)


def test_a_curve_on_the_floor_still_goes_up(env):
    scene, _sel, _hist, _ctx, proc = env
    _start(proc, scene.add(g.make_polyline([(0, 0, 0), (5, 5, 0),
                                            (10, 0, 0)])))
    assert proc.request.axis_lock[1] == (0.0, 0.0, 1.0)


def test_a_straight_line_still_goes_up(env):
    scene, _sel, _hist, _ctx, proc = env
    _start(proc, scene.add(g.make_line((0, 0, 0), (10, 0, 0))))
    assert proc.request.axis_lock[1] == (0.0, 0.0, 1.0)


def test_direction_by_two_points_and_the_options_stay(env):
    scene, _sel, _hist, _ctx, proc = env
    _start(proc, scene.add(g.make_circle((0, 0, 0), 5)))
    proc.provide_text("BothSides=Yes")
    proc.provide_text("Direction")
    proc.provide_text("0,0,0")
    proc.provide_text("1,0,1")
    assert dict(proc.option_chips())["BothSides"] == "Yes"
    proc.provide_text("BothSides=No")
    proc.provide_text("10")
    solid = scene.all()[-1]
    assert solid.kind == "solid" and g.is_valid(solid.shape)
    assert _size(solid.shape)[2] == pytest.approx(10 / 2 ** 0.5, abs=1e-5)


def test_direction_by_axis_and_back_to_automatic(env):
    scene, _sel, _hist, _ctx, proc = env
    _start(proc, scene.add(_arch()))
    auto = proc.request.axis_lock[1]
    proc.provide_text("Direction")
    proc.provide_text("Z")
    assert proc.request.axis_lock[1] == (0.0, 0.0, 1.0)
    proc.provide_text("Direction")
    proc.provide_text("Automatic")
    assert proc.request.axis_lock[1] == auto


def test_a_standing_line_asks_which_way(env):
    scene, _sel, _hist, _ctx, proc = env
    _start(proc, scene.add(g.make_line((0, 0, 0), (0, 0, 10))))
    assert isinstance(proc.request, PointReq)
    assert "Automatic" in proc.request.extra_options
    proc.provide_text("X")
    proc.provide_text("4")
    assert _size(scene.all()[-1].shape) == pytest.approx([4, 0, 10], abs=1e-5)


def test_a_circle_is_not_extruded_within_its_own_plane(env):
    scene, _sel, _hist, _ctx, proc = env
    _start(proc, scene.add(g.make_circle((0, 0, 0), 5)))
    proc.provide_text("Direction")
    proc.provide_text("X")
    assert "Automatic" in proc.request.extra_options     # asked again
    proc.provide_text("Z")
    proc.provide_text("2")
    assert scene.all()[-1].kind == "solid"
