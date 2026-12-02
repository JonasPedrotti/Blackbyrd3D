"""Untrim takes the loop a clicked trim edge is on; UntrimHoles, UntrimAll
and UntrimBorder take whole surfaces."""

import math

import pytest

import blackbyrd3d.commands  # registers commands  # noqa: F401
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


@pytest.fixture
def env():
    scene = Scene()
    selection = SelectionManager(scene)
    history = History(scene)
    ctx = CommandContext(scene, selection, history)
    return scene, selection, CommandProcessor(ctx)


def _two_holes():
    disc = g.planar_face(g.make_circle((0, 0, 0), 5))
    a = g.planar_face(g.make_circle((2, 0, 0), 1))
    b = g.planar_face(g.make_circle((-2, 0, 0), 1))
    return g.boolean_difference(g.boolean_difference(disc, a), b)


def _edge_index_near(shape, x):
    for i, e in enumerate(g.edges_of(shape)):
        lo, hi = g.bbox(e)
        if lo[0] - 1e-6 <= x <= hi[0] + 1e-6 and hi[0] - lo[0] < 3:
            return i
    raise AssertionError("no hole edge there")


def test_a_clicked_hole_edge_removes_only_that_hole(env):
    scene, sel, proc = env
    srf = scene.add(_two_holes())
    proc.run("untrim")
    proc.click_edge(srf.id, _edge_index_near(srf.shape, 2.0))
    assert proc.busy
    shape = scene.get(srf.id).shape
    assert g.surface_area(shape) == pytest.approx(math.pi * 24, rel=1e-4)
    assert len(g.trim_loops(shape)[1]) == 1


def test_the_command_stays_open_for_the_next_hole(env):
    scene, sel, proc = env
    srf = scene.add(_two_holes())
    proc.run("untrim")
    proc.click_edge(srf.id, _edge_index_near(srf.shape, 2.0))
    proc.click_edge(srf.id, _edge_index_near(scene.get(srf.id).shape, -2.0))
    proc.provide_text("")
    assert not proc.busy
    assert g.surface_area(scene.get(srf.id).shape) == pytest.approx(
        math.pi * 25, rel=1e-4)


def test_keep_trim_objects_leaves_the_loop_as_a_curve(env):
    scene, sel, proc = env
    srf = scene.add(_two_holes())
    proc.run("untrim")
    proc.provide_text("KeepTrimObjects=Yes")
    proc.click_edge(srf.id, _edge_index_near(srf.shape, -2.0))
    curves = [o for o in scene.all() if o.kind == "curve"]
    assert len(curves) == 1
    assert g.curve_length(curves[0].shape) == pytest.approx(2 * math.pi,
                                                           rel=1e-4)


def test_a_whole_surface_loses_its_holes(env):
    scene, sel, proc = env
    srf = scene.add(_two_holes())
    proc.run("untrim")
    proc.click_object(srf.id)
    proc.finish_selection()
    proc.provide_text("")
    assert not proc.busy
    assert g.surface_area(scene.get(srf.id).shape) == pytest.approx(
        math.pi * 25, rel=1e-4)


@pytest.mark.parametrize("cmd, holes", [("untrimholes", 0),
                                        ("untrimhole", 0),
                                        ("untrimborder", 2),
                                        ("untrimall", 0)])
def test_the_variants(env, cmd, holes):
    scene, sel, proc = env
    srf = scene.add(_two_holes())
    proc.run(cmd)
    proc.click_object(srf.id)
    proc.finish_selection()
    assert not proc.busy
    outer, inner = g.trim_loops(scene.get(srf.id).shape)
    assert len(inner) == holes
    if cmd in ("untrimborder", "untrimall"):
        assert g.curve_length(outer) > 2 * math.pi * 5 + 1


def _hole_edge(shape):
    edges = g.edges_of(shape)
    for f in g.faces_of(shape):
        inner = g.trim_loops(f)[1]
        if inner:
            e = g.edges_of(inner[0])[0]
            return next(i for i, x in enumerate(edges) if x.IsSame(e))
    raise AssertionError("no hole loop")


@pytest.mark.parametrize("feature", ["hole", "boss"])
def test_a_clicked_loop_on_a_solid_closes_the_feature(env, feature):
    scene, sel, proc = env
    box = g.make_box((0, 0, 0), 10, 10, 5)
    if feature == "hole":
        shape = g.boolean_difference(box, g.make_cylinder((5, 5, -1), 2, 7))
    else:
        shape = g.boolean_union(box, g.make_box((3, 3, 5), 4, 4, 2))
    solid = scene.add(shape)
    proc.run("untrim")
    proc.click_edge(solid.id, _hole_edge(solid.shape))
    proc.provide_text("")
    assert not proc.busy
    out = scene.get(solid.id).shape
    assert len(g.faces_of(out)) == 6
    assert g.volume(out) == pytest.approx(500.0, rel=1e-6)


def test_untrimholes_closes_every_hole_of_a_solid(env):
    scene, sel, proc = env
    box = g.make_box((0, 0, 0), 20, 10, 5)
    for x in (5, 15):
        box = g.boolean_difference(box, g.make_cylinder((x, 5, -1), 2, 7))
    solid = scene.add(box)
    proc.run("untrimholes")
    proc.click_object(solid.id)
    proc.finish_selection()
    out = scene.get(solid.id).shape
    assert len(g.faces_of(out)) == 6
    assert g.volume(out) == pytest.approx(1000.0, rel=1e-6)
