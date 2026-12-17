"""Fillet and Chamfer take edges clicked on a solid, as many as wanted.

Clicking an edge at the first prompt starts picking edges: every click
adds one, a click on a picked one lets it go, and Enter asks for one size,
previewed while it is typed. filletedge and chamferedge work the same way.
"""
import pytest

from blackbyrd3d.commands.base import EdgeReq
from blackbyrd3d.core import geometry as g


@pytest.fixture
def box(env):
    scene = env[0]
    return scene.add(g.make_box((0, 0, 0), 10, 10, 10), name="Box")


def _round_two_edges(proc, box, command):
    proc.run(command)
    proc.click_edge(box.id, 0)
    assert isinstance(proc.request, EdgeReq)
    proc.click_edge(box.id, 3)
    proc.click_edge(box.id, 5)
    proc.click_edge(box.id, 5)          # let go again
    assert proc.picked_edges() == [(box.id, "edge", 0), (box.id, "edge", 3)]
    assert "2 edge(s)" in proc.prompt_text()
    proc.provide_text("")


@pytest.mark.parametrize("command", ["fillet", "filletedge"])
def test_clicked_edges_are_filleted(env, box, command):
    scene, _sel, _hist, _ctx, proc = env
    _round_two_edges(proc, box, command)
    assert proc.preview_shape("1") is not None
    assert g.volume(scene.get(box.id).shape) == pytest.approx(1000)
    proc.provide_text("1")
    assert not proc.busy
    one_edge = (1 - 3.14159 / 4) * 10
    assert g.volume(scene.get(box.id).shape) == pytest.approx(
        1000 - 2 * one_edge, rel=1e-3)


@pytest.mark.parametrize("command", ["chamfer", "chamferedge"])
def test_clicked_edges_are_chamfered(env, box, command):
    scene, _sel, _hist, _ctx, proc = env
    _round_two_edges(proc, box, command)
    assert proc.preview_shape("1") is not None
    proc.provide_text("1")
    assert not proc.busy
    assert g.volume(scene.get(box.id).shape) == pytest.approx(
        1000 - 2 * 0.5 * 10, rel=1e-3)


def test_enter_with_no_edge_left_ends_the_command(env, box):
    scene, _sel, _hist, _ctx, proc = env
    proc.run("fillet")
    proc.click_edge(box.id, 0)
    proc.click_edge(box.id, 0)
    proc.provide_text("")
    assert not proc.busy
    assert g.volume(scene.get(box.id).shape) == pytest.approx(1000)


def _kinked_bar(scene):
    """A bar whose long edges bend by 10, 10 and then 30 degrees."""
    import math
    pts = [(0.0, 0.0, 0.0)]
    for h in (0, 10, 20, 50):
        x, y, _z = pts[-1]
        a = math.radians(h)
        pts.append((x + 30 * math.cos(a), y + 30 * math.sin(a), 0.0))
    outline = pts + [(x, y + 20, 0.0) for x, y, _z in reversed(pts)]
    solid = g.extrude(g.make_polyline(outline, closed=True), (0, 0, 1), 15,
                      cap=True)
    return scene.add(solid, name="Bar")


def _first_top_edge(shape):
    for i, e in enumerate(g.edges_of(shape)):
        a, b = g.curve_endpoints(e)
        if (abs(a[2] - 15) < 1e-6 and abs(b[2] - 15) < 1e-6
                and {round(a[0], 3), round(b[0], 3)} == {0.0, 30.0}
                and abs(a[1]) < 1e-6 and abs(b[1]) < 1e-6):
            return i
    raise AssertionError("no first top edge")


def test_select_chain_picks_the_whole_chain_at_once(env, monkeypatch):
    scene, _sel, _hist, ctx, proc = env
    said = []
    monkeypatch.setattr(ctx, "echo", said.append)
    bar = _kinked_bar(scene)
    first = _first_top_edge(bar.shape)
    chain = sorted(g.edge_chain(bar.shape, first))
    assert len(chain) >= 3
    proc.run("fillet")
    proc.click_edge(bar.id, first)
    assert proc.keyword_chips() == ["SelectChain", "All"]
    proc.provide_text("SelectChain")
    assert proc.busy
    assert sorted(i for _o, _k, i in proc.picked_edges()) == chain
    proc.provide_text("")
    assert proc.option_chips() == []
    proc.provide_text("1")
    assert not proc.busy
    assert f"Filleted {len(chain)} edge(s)." in said


def test_a_solid_named_still_gets_every_edge(env, box):
    scene, _sel, _hist, _ctx, proc = env
    proc.run("filletedge")
    proc.click_object(box.id)
    proc.finish_selection()
    proc.provide_text("1")
    assert g.volume(scene.get(box.id).shape) < 1000 - 2 * 2


def test_the_chamfer_distance_is_dragged_off_the_picked_edge(env, box):
    import math

    from blackbyrd3d.commands import dragging
    _scene, _sel, _hist, _ctx, proc = env
    proc.run("chamfer")
    proc.click_edge(box.id, 0)
    proc.click_edge(box.id, 7)
    proc.provide_text("")
    base, _dir = proc.request.number_from
    edge = g.edges_of(box.shape)[7]
    assert math.dist(base, dragging.curve_middle(edge)) < 1e-6
    assert proc.request.rubber_from == base


@pytest.mark.parametrize("command", ["fillet", "filletedge"])
def test_the_radius_for_clicked_edges_defaults_to_zero(env, box, command):
    scene, _sel, _hist, _ctx, proc = env
    proc.run(command)
    proc.click_edge(box.id, 0)
    proc.provide_text("")
    assert proc.request.default == "0"
    proc.provide_text("")
    assert not proc.busy
    assert g.volume(scene.get(box.id).shape) == pytest.approx(1000)


def test_the_curve_chamfer_distance_defaults_to_zero(env):
    scene, _sel, _hist, _ctx, proc = env
    rect = scene.add(g.make_rectangle((0.0, 0.0, 0.0), (10.0, 10.0, 0.0)))
    proc.run("chamfer")
    proc.click_object(rect.id, at=(8.0, 0.0, 0.0))
    proc.click_object(rect.id, at=(10.0, 2.0, 0.0))
    assert proc.request.default == "0"
    proc.provide_text("")
    assert not proc.busy
    assert len(g.edges_of(scene.get(rect.id).shape)) == 4
