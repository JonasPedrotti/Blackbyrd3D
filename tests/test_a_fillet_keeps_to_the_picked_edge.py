"""A fillet or chamfer works on the edges picked. The kernel carries on along
every edge that runs on smoothly, so the upright corner under an earlier
fillet took the next top edge with it."""
import math

import pytest

from blackbyrd3d.core import geometry as g

BOTH = pytest.mark.parametrize("command", ["fillet", "chamfer"])


def _edge(shape, *ends):
    for i, e in enumerate(g.edges_of(shape)):
        have = g.curve_endpoints(e)
        if all(min(math.dist(p, q) for q in have) < 1e-3 for p in ends):
            return i
    raise AssertionError("no such edge")


def _filleted_box():
    """40 x 40 x 20 with the front top edge rounded by 4."""
    box = g.make_box((0, 0, 0), 40, 40, 20)
    return g.fillet_edges(box, 4, edges=[
        g.edges_of(box)[_edge(box, (0, 0, 20), (40, 0, 20))]])


UPRIGHT = ((40, 0, 0), (40, 0, 16))
TOP = ((40, 4, 20), (40, 40, 20))


@BOTH
@pytest.mark.parametrize("size", [2, 4, 6])
def test_the_corner_under_a_fillet_is_rounded_alone(env, command, size):
    scene, _sel, _hist, _ctx, proc = env
    shape = _filleted_box()
    obj = scene.add(shape)
    proc.run(command)
    proc.click_edge(obj.id, _edge(shape, *UPRIGHT))
    proc.provide_text("")
    proc.provide_text(str(size))
    assert not proc.busy
    made = scene.get(obj.id).shape
    assert g.is_valid(made) and g.shape_kind(made) == "solid"
    assert len(g.faces_of(made)) == 8
    _edge(made, (40, 40, 20), (40, 40, 0))
    top = [e for e in g.edges_of(made)
           if all(abs(p[0] - 40) < 1e-6 and abs(p[2] - 20) < 1e-6
                  for p in g.curve_endpoints(e))]
    assert len(top) == 1, "The top edge beside it is still sharp"
    per_length = size ** 2 * (1 - math.pi / 4 if command == "fillet" else 0.5)
    gone = g.volume(shape) - g.volume(made)
    assert per_length * 16 < gone < per_length * 20


@pytest.mark.parametrize("chamfer", [False, True])
def test_the_top_edge_leaves_the_corner_alone(chamfer):
    shape = _filleted_box()
    made, chain = g.fillet_picked_edges(
        shape, 2, [g.edges_of(shape)[_edge(shape, *TOP)]], chamfer=chamfer)
    assert not chain and len(g.faces_of(made)) == 8
    _edge(made, (40, 0, 0), (40, 0, 16))


def test_both_picked_still_run_into_each_other():
    shape = _filleted_box()
    edges = g.edges_of(shape)
    picks = [edges[_edge(shape, *ends)] for ends in (UPRIGHT, TOP)]
    made, chain = g.fillet_picked_edges(shape, 3, picks)
    assert not chain
    assert g.volume(made) == pytest.approx(
        g.volume(g.fillet_edges(shape, 3, edges=picks)))


def _upright_at(solid, x, y):
    return next(e for e in g.edges_of(solid) if all(
        math.dist(p[:2], (x, y)) < 1e-6 for p in g.curve_endpoints(e)))


def test_a_pockets_corner_over_a_rounded_floor_is_filled_alone():
    solid = g.boolean_difference(g.make_box((0, 0, 0), 60, 60, 30),
                                 g.make_box((10, 10, 10), 40, 40, 30))
    solid = g.fillet_edges(solid, 4, edges=[
        g.edges_of(solid)[_edge(solid, (10, 10, 10), (50, 10, 10))]])
    before = len(g.faces_of(solid))
    made, chain = g.fillet_picked_edges(solid, 3, [_upright_at(solid, 10, 10)])
    assert not chain and g.is_valid(made)
    gained = g.volume(made) - g.volume(solid)
    per_length = 9 * (1 - math.pi / 4)
    assert per_length * 16 < gained < per_length * 20
    assert len(g.faces_of(made)) == before + 1


def test_an_inside_corner_under_an_outside_rounding_grows_no_fin():
    pts = [(0, 0, 0), (40, 0, 0), (40, 10, 0), (10, 10, 0), (10, 40, 0),
           (0, 40, 0)]
    solid = g.extrude(g.make_polyline(pts, closed=True), (0, 0, 1), 20,
                      cap=True)
    solid = g.fillet_edges(solid, 3, edges=[
        g.edges_of(solid)[_edge(solid, (10, 10, 20), (40, 10, 20))]])
    inside = [_upright_at(solid, 10, 10)]
    try:
        made, chain = g.fillet_picked_edges(solid, 2, inside)
    except g.GeometryError:
        return                           # the kernel refuses that chain
    assert chain and g.is_valid(made)


def test_an_edge_that_cannot_stand_alone_takes_its_chain_and_says_so(
        env, monkeypatch):
    scene, _sel, _hist, ctx, proc = env
    said = []
    monkeypatch.setattr(ctx, "echo", said.append)
    box = g.make_box((0, 0, 0), 40, 40, 20)
    edges = g.edges_of(box)
    shape = g.fillet_edges(box, 6, edges=[
        edges[_edge(box, (x, y, 0), (x, y, 20))]
        for x in (0, 40) for y in (0, 40)])
    obj = scene.add(shape)
    proc.run("fillet")
    proc.click_edge(obj.id, _edge(shape, (34, 0, 20), (40, 6, 20)))
    proc.provide_text("")
    proc.provide_text("2")
    assert any("whole chain" in line for line in said)
    assert g.is_valid(scene.get(obj.id).shape)


def test_a_size_too_big_is_refused(env):
    scene, _sel, _hist, _ctx, proc = env
    shape = _filleted_box()
    obj = scene.add(shape)
    proc.run("fillet")
    proc.click_edge(obj.id, _edge(shape, *UPRIGHT))
    proc.provide_text("")
    proc.provide_text("60")
    assert not proc.busy
    assert g.volume(scene.get(obj.id).shape) == pytest.approx(
        g.volume(shape))
