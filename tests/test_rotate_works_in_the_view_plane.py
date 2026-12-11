"""Rotate turns in the plane of the view, as in Rhino.

Reference points snapped above or below that plane count by their shadow
on it, and while turning you see both radii, the arc between them, the
line down from a snapped point and the angle by the cursor.
"""

import numpy as np
import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g


def _rotating_box(proc, scene):
    box = scene.add(g.make_box((1, 0, 0), 1, 1, 1))
    proc.run("rotate")
    proc.click_object(box.id)
    proc.finish_selection()
    proc.provide_text("0,0,0")
    return box


def test_points_off_the_plane_turn_by_their_shadow(env):
    scene, _sel, _hist, _ctx, proc = env
    _rotating_box(proc, scene)
    proc.provide_text("1,0,5")           # above +X
    proc.provide_text("0,1,-3")          # below +Y: a quarter turn
    lo, hi = g.bbox(scene.all()[0].shape)
    assert hi[1] == pytest.approx(2, abs=1e-6)
    assert (lo[2], hi[2]) == pytest.approx((0, 1), abs=1e-6)


def test_the_guides_show_radii_arc_and_the_drop_to_the_plane(env):
    scene, _sel, _hist, _ctx, proc = env
    _rotating_box(proc, scene)
    proc.provide_text("2,0,4")
    req = proc.request
    lines = req.guide_fn((0.0, 3.0, 2.0))
    ends = [tuple(np.round(line[-1], 6)) for line in lines]
    assert (2.0, 0.0, 4.0) not in ends   # the picked reference has no drop
    assert (3.0, 0.0, 0.0) in ends       # its axis runs on out to the arc
    assert (0.0, 3.0, 0.0) in ends       # the radius to the cursor's shadow
    arc = max(lines, key=len)
    assert np.linalg.norm(arc[-1]) == pytest.approx(3.0)
    assert all(abs(p[2]) < 1e-9 for p in arc)
    assert tuple(lines[-1][-1]) == pytest.approx((0.0, 3.0, 2.0))
    assert req.readout_fn((0.0, 3.0, 2.0)) == "90.00°"
    assert (2.0, 0.0, 4.0) in [tuple(p) for p in req.rubber_pts]
    assert req.dots_fn((0.0, 3.0, 2.0)) == [
        pytest.approx((3.0, 0.0, 0.0)), pytest.approx((0.0, 3.0, 0.0))]


def test_the_first_reference_is_lifted_onto_the_plane_of_the_center(env):
    scene, _sel, _hist, _ctx, proc = env
    box = scene.add(g.make_box((1, 0, 0), 1, 1, 1))
    proc.run("rotate")
    proc.click_object(box.id)
    proc.finish_selection()
    proc.provide_text("0,0,5")           # center up on a box
    req = proc.request
    assert req.pick_plane is None        # unsnapped it stays on the grid
    cursor = (3.0, 0.0, 0.0)
    assert req.dots_fn(cursor) == [pytest.approx((3.0, 0.0, 5.0))]
    lines = req.guide_fn(cursor)
    assert [tuple(p) for p in lines[-1]] == [
        pytest.approx((3.0, 0.0, 5.0)), pytest.approx(cursor)]
    circle = max(lines, key=len)
    assert all(abs(p[2] - 5.0) < 1e-9 for p in circle)
    assert all(np.linalg.norm(np.subtract(p, (0, 0, 5))) == pytest.approx(3)
               for p in circle)


def test_a_typed_angle_puts_the_band_where_it_turns_to(env):
    scene, _sel, _hist, _ctx, proc = env
    _rotating_box(proc, scene)
    proc.provide_text("2,0,0")
    assert proc.request.typed_at(90.0) == pytest.approx((0.0, 2.0, 0.0))


@pytest.fixture
def win():
    w = MainWindow()
    w.resize(1000, 700)
    yield w
    w._save_changes_first = lambda: True
    w.close()


def test_the_tooltip_shows_the_angle(win):
    win.scene.add(g.make_box((1, 0, 0), 1, 1, 1))
    win.selection.set([o.id for o in win.scene.all()])
    win.run_command("rotate")
    win.processor.provide_text("0,0,0")
    win.processor.provide_text("1,0,0")
    win._refresh_rubber((0.0, 1.0, 0.0), win.viewport)
    assert "90.00°" in win.viewport._draw_readout.text()
