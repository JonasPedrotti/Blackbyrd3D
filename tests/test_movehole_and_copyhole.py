"""MoveHole takes a hole, boss or pocket somewhere else and closes where it
was; CopyHole leaves it and puts more of it wherever is clicked."""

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
    return scene, CommandProcessor(ctx)


def _plate(feature):
    box = g.make_box((0, 0, 0), 100, 60, 10)
    if feature == "boss":
        return g.boolean_union(box, g.make_cylinder((20, 30, 10), 5, 8))
    cyl = (g.make_cylinder((20, 30, -1), 5, 12) if feature == "through"
           else g.make_cylinder((20, 30, 5), 5, 6))
    return g.boolean_difference(box, cyl)


def _top_edge(shape, x):
    for i, e in enumerate(g.edges_of(shape)):
        c = g.centroid(e)
        if abs(c[0] - x) < 1e-6 and c[2] > 9:
            return i
    raise AssertionError("no feature edge there")


@pytest.mark.parametrize("feature", ["through", "pocket", "boss"])
def test_movehole_moves_the_feature_and_closes_where_it_was(env, feature):
    scene, proc = env
    solid = scene.add(_plate(feature))
    before = g.volume(solid.shape)
    proc.run("movehole")
    proc.click_edge(solid.id, _top_edge(solid.shape, 20))
    proc.provide_text("")
    proc.provide_text("20,30,10")
    proc.provide_text("70,30,10")
    assert not proc.busy
    shape = scene.get(solid.id).shape
    assert g.volume(shape) == pytest.approx(before, rel=1e-6)
    assert len(g.faces_of(shape)) == len(g.faces_of(_plate(feature)))
    assert _top_edge(shape, 70) is not None
    with pytest.raises(AssertionError):
        _top_edge(shape, 20)


def test_copyhole_adds_a_hole_at_every_point(env):
    scene, proc = env
    solid = scene.add(_plate("through"))
    one = 100 * 60 * 10 - g.volume(solid.shape)
    proc.run("copyhole")
    proc.click_edge(solid.id, _top_edge(solid.shape, 20))
    proc.provide_text("")
    proc.provide_text("20,30,10")
    proc.provide_text("50,30,10")
    proc.provide_text("80,30,10")
    proc.provide_text("")
    assert not proc.busy
    shape = scene.get(solid.id).shape
    assert g.volume(shape) == pytest.approx(100 * 60 * 10 - 3 * one,
                                            rel=1e-6)
    for x in (20, 50, 80):
        _top_edge(shape, x)


def test_one_click_takes_the_whole_loop_of_a_square_hole(env):
    scene, proc = env
    plate = g.boolean_difference(g.make_box((0, 0, 0), 100, 60, 10),
                                 g.make_box((10, 20, -1), 20, 20, 12))
    solid = scene.add(plate)
    edge = next(i for i, e in enumerate(g.edges_of(plate))
                if g.centroid(e)[2] > 9 and 10 <= g.centroid(e)[0] <= 30
                and 20 <= g.centroid(e)[1] <= 40)
    proc.run("movehole")
    proc.click_edge(solid.id, edge)
    assert len(proc.ctx.selection.subobjects) == 4
    proc.provide_text("")
    proc.provide_text("10,20,10")
    proc.provide_text("60,20,10")
    assert not proc.busy
    lo, hi = g.bbox(g.boolean_difference(
        g.make_box((0, 0, 0), 100, 60, 10), scene.get(solid.id).shape))
    assert lo[0] == pytest.approx(60, abs=1e-6)


def test_the_preview_is_the_holes_edges_drawn_over_the_solid(env):
    scene, proc = env
    solid = scene.add(_plate("through"))
    proc.run("movehole")
    assert proc.request.gumball is False
    proc.click_edge(solid.id, _top_edge(solid.shape, 20))
    proc.provide_text("")
    standing = proc.request.standing_ghost
    assert standing is not None and not standing.has_faces
    proc.provide_text("20,30,10")
    assert proc.request.ghost_on_top
    lo, hi = proc.preview_for((70, 30, 10)).bounds()
    assert (lo[0] + hi[0]) / 2 == pytest.approx(70, abs=1e-3)
    assert hi[2] - lo[2] == pytest.approx(10, abs=1e-3)


def _two_plates(scene):
    first = scene.add(_plate("through"))
    second = scene.add(g.make_box((200, 0, 0), 100, 60, 10))
    return first, second


def test_movehole_takes_the_hole_to_another_solid(env):
    scene, proc = env
    first, second = _two_plates(scene)
    proc.run("movehole")
    proc.click_edge(first.id, _top_edge(first.shape, 20))
    proc.provide_text("")
    proc.provide_text("20,30,10")
    proc.provide_text("250,30,10")
    assert not proc.busy
    assert g.volume(scene.get(first.id).shape) == pytest.approx(60000)
    assert g.volume(scene.get(second.id).shape) == pytest.approx(
        g.volume(_plate("through")))
    _top_edge(scene.get(second.id).shape, 250)


def test_copyhole_puts_the_hole_into_another_solid_too(env):
    scene, proc = env
    first, second = _two_plates(scene)
    hole_volume = g.volume(first.shape)
    proc.run("copyhole")
    proc.click_edge(first.id, _top_edge(first.shape, 20))
    proc.provide_text("")
    proc.provide_text("20,30,10")
    proc.provide_text("250,30,10")
    proc.provide_text("")
    assert not proc.busy
    assert g.volume(scene.get(first.id).shape) == pytest.approx(hole_volume)
    assert g.volume(scene.get(second.id).shape) == pytest.approx(hole_volume)


def test_a_hole_put_where_no_solid_is_changes_nothing(env):
    scene, proc = env
    first, second = _two_plates(scene)
    before = g.volume(first.shape)
    proc.run("copyhole")
    proc.click_edge(first.id, _top_edge(first.shape, 20))
    proc.provide_text("")
    proc.provide_text("20,30,10")
    proc.provide_text("150,30,10")
    assert proc.busy
    assert g.volume(scene.get(first.id).shape) == pytest.approx(before)
    assert g.volume(scene.get(second.id).shape) == pytest.approx(60000)
