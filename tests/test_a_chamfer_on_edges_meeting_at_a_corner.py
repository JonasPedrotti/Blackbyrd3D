"""Two edges meeting at a corner chamfer together as they do one by one. The
kernel built the pair broken beside an earlier chamfered corner."""
import math

import pytest

from blackbyrd3d.core import geometry as g


def _edge(shape, *ends):
    for i, e in enumerate(g.edges_of(shape)):
        have = g.curve_endpoints(e)
        if all(min(math.dist(p, q) for q in have) < 1e-3 for p in ends):
            return i
    raise AssertionError("no such edge")


def _chamfered_corner():
    """40 x 40 x 20, the front right corner bevelled by 0.5 on all three
    edges."""
    box = g.make_box((0, 0, 0), 40, 40, 20)
    edges = g.edges_of(box)
    return g.fillet_edges(box, 0.5, chamfer=True, edges=[
        edges[_edge(box, *ends)] for ends in (
            ((0, 0, 20), (40, 0, 20)), ((40, 0, 20), (40, 40, 20)),
            ((40, 0, 0), (40, 0, 20)))])


FRONT = ((0, 0.5, 20), (39.5, 0.5, 20))
RIGHT = ((39.5, 0.5, 20), (39.5, 40, 20))


def test_the_pair_chamfers_together():
    shape = _chamfered_corner()
    edges = g.edges_of(shape)
    made, chain = g.fillet_picked_edges(
        shape, 0.5, [edges[_edge(shape, *FRONT)], edges[_edge(shape, *RIGHT)]],
        chamfer=True)
    assert not chain
    assert g.is_valid(made) and g.shape_kind(made) == "solid"
    gone = g.volume(shape) - g.volume(made)
    assert 5 < gone < 10
    for ends in (FRONT, RIGHT):
        with pytest.raises(AssertionError):
            _edge(made, *ends)


def test_the_command_chamfers_both(env):
    scene, _sel, _hist, _ctx, proc = env
    shape = _chamfered_corner()
    obj = scene.add(shape)
    proc.run("chamfer")
    proc.click_edge(obj.id, _edge(shape, *FRONT))
    proc.click_edge(obj.id, _edge(shape, *RIGHT))
    proc.provide_text("")
    proc.provide_text("0.5")
    assert not proc.busy
    made = scene.get(obj.id).shape
    assert g.is_valid(made)
    assert g.volume(made) < g.volume(shape) - 5
