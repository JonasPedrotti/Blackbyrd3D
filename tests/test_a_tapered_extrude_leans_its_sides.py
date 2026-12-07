"""extrudetapered extrudes closed outlines into solids whose sides lean in
by a draft angle towards the far end, the way a mould wants them: the base
stays as drawn, holes widen as the outside narrows, a negative angle flares
the sides, and past the point where the sides meet it stops there."""

import math

import pytest

from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager

import blackbyrd3d.commands  # noqa: F401


def _square(x0, y0, size, z=0.0):
    return g.make_polyline([(x0, y0, z), (x0 + size, y0, z),
                            (x0 + size, y0 + size, z), (x0, y0 + size, z)],
                           closed=True)


def _run(shapes, angle, dist):
    scene = Scene()
    ctx = CommandContext(scene, SelectionManager(scene), History(scene))
    proc = CommandProcessor(ctx)
    objs = [scene.add(s) for s in shapes]
    proc.run("extrudetapered")
    for o in objs:
        proc.click_object(o.id)
    proc.finish_selection()
    ctx.replay_aim = ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    for text in (str(angle), str(dist)):
        if proc.busy:
            proc.provide_text(text)
    assert not proc.busy
    return scene, [o for o in scene.all() if o.kind == "solid"]


def _section(shape, z):
    return sorted((g.bbox(w) for w in g.section_curves(shape, (0, 0, z),
                                                       (0, 0, 1))),
                  key=lambda b: b[0][0])


def test_the_sides_lean_in_and_the_base_stays():
    _scene, solids = _run([_square(0, 0, 40)], 5, 20)
    assert len(solids) == 1
    inset = 19.9 * math.tan(math.radians(5))
    (lo, hi), = _section(solids[0].shape, 19.9)
    assert lo[0] == pytest.approx(inset, abs=1e-3)
    assert hi[0] == pytest.approx(40 - inset, abs=1e-3)
    (lo, hi), = _section(solids[0].shape, 0.1)
    assert lo[0] == pytest.approx(0.1 * math.tan(math.radians(5)), abs=1e-3)


def test_a_hole_widens_as_the_outside_narrows():
    _scene, solids = _run([_square(0, 0, 40), _square(15, 15, 10)], 5, 20)
    assert len(solids) == 1
    inset = 19.9 * math.tan(math.radians(5))
    outer, hole = _section(solids[0].shape, 19.9)
    assert outer[0][0] == pytest.approx(inset, abs=1e-3)
    assert hole[0][0] == pytest.approx(15 - inset, abs=1e-3)


def test_a_negative_angle_flares_the_sides():
    _scene, solids = _run([_square(0, 0, 40)], -5, 20)
    (lo, _hi), = _section(solids[0].shape, 19.9)
    assert lo[0] == pytest.approx(-19.9 * math.tan(math.radians(5)), abs=1e-3)


def test_extruding_downwards_leans_towards_the_far_end():
    _scene, solids = _run([_square(0, 0, 40)], 5, -20)
    lo, hi = g.bbox(solids[0].shape)
    assert (lo[2], hi[2]) == pytest.approx((-20, 0), abs=1e-6)
    (sec_lo, _), = _section(solids[0].shape, -19.9)
    assert sec_lo[0] == pytest.approx(19.9 * math.tan(math.radians(5)),
                                      abs=1e-3)


def test_a_circle_becomes_a_cone_stump():
    _scene, solids = _run([g.make_circle((0, 0, 0), 20)], 5, 20)
    (lo, _hi), = _section(solids[0].shape, 19.9)
    assert lo[0] == pytest.approx(-20 + 19.9 * math.tan(math.radians(5)),
                                  abs=1e-3)


def test_an_open_curve_is_refused():
    scene, solids = _run([g.make_polyline([(0, 0, 0), (10, 0, 0),
                                           (10, 10, 0)])], 5, 20)
    assert solids == []
    assert len(scene.all()) == 1


def test_too_far_for_its_angle_stops_where_the_sides_meet():
    _scene, solids = _run([_square(0, 0, 10)], 60, 20)
    assert len(solids) == 1
    _lo, hi = g.bbox(solids[0].shape)
    assert hi[2] == pytest.approx(5 / math.tan(math.radians(60)), abs=1e-4)


def _smallest_face_and_edge(shape):
    from blackbyrd3d.core import occ
    return (min(occ.surface_properties(f).Mass() for f in g.faces_of(shape)),
            min(occ.linear_properties(e).Mass() for e in g.edges_of(shape)))


@pytest.mark.parametrize("width, faces", [(10, 5), (30, 5)],
                         ids=["tip", "ridge"])
def test_at_the_peak_no_sliver_of_a_cap_is_left(width, faces):
    _scene, solids = _run([_square(0, 0, 10) if width == 10 else
                           g.make_polyline([(0, 0, 0), (10, 0, 0),
                                            (10, 30, 0), (0, 30, 0)],
                                           closed=True)], 60, 20)
    shape = solids[0].shape
    assert len(g.faces_of(shape)) == faces
    face, edge = _smallest_face_and_edge(shape)
    assert face > 1 and edge > 1
    _lo, hi = g.bbox(shape)
    assert hi[2] == pytest.approx(5 / math.tan(math.radians(60)), abs=1e-4)


def test_a_cone_run_to_its_tip_keeps_its_size():
    _scene, solids = _run([g.make_circle((0, 0, 0), 10)], 45, 50)
    assert g.volume(solids[0].shape) == pytest.approx(math.pi * 1000 / 3,
                                                      rel=1e-3)


@pytest.mark.parametrize("make", [
    lambda: g.planar_face(_square(0, 0, 40)),
    lambda: g.corner_surface([(0, 0, 0), (40, 0, 0), (40, 40, 0),
                              (0, 40, 0)]),
], ids=["planarsrf", "plane"])
def test_a_flat_surface_tapers_like_its_outline(make):
    _scene, solids = _run([make()], 5, 20)
    assert len(solids) == 1
    (lo, _hi), = _section(solids[0].shape, 19.9)
    assert lo[0] == pytest.approx(19.9 * math.tan(math.radians(5)), abs=1e-3)


def test_a_hole_closing_under_a_flare_stops_where_it_closes():
    _scene, solids = _run([_square(0, 0, 40), _square(15, 15, 10)], -10, 50)
    _lo, hi = g.bbox(solids[0].shape)
    assert hi[2] == pytest.approx(5 / math.tan(math.radians(10)), abs=1e-2)


def test_the_angle_can_be_changed_while_picking_the_distance():
    scene = Scene()
    ctx = CommandContext(scene, SelectionManager(scene), History(scene))
    proc = CommandProcessor(ctx)
    square = scene.add(_square(0, 0, 40))
    proc.run("extrudetapered")
    proc.click_object(square.id)
    proc.finish_selection()
    ctx.replay_aim = ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    proc.provide_text("5")
    assert "DraftAngle=5" in proc.keyword_chips()
    proc.provide_text("d")
    proc.provide_text("10")
    assert "DraftAngle=10" in proc.keyword_chips()
    proc.provide_text("20")
    assert not proc.busy
    solid = scene.all()[-1]
    (lo, _hi), = _section(solid.shape, 19.9)
    assert lo[0] == pytest.approx(19.9 * math.tan(math.radians(10)),
                                  abs=1e-3)


def test_zero_degrees_is_a_plain_extrusion():
    _scene, solids = _run([_square(0, 0, 40)], 0, 20)
    assert g.volume(solids[0].shape) == pytest.approx(40 * 40 * 20)
