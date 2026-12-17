"""All in Fillet and Chamfer: every edge of a solid, every corner of a
polyline, in one go."""
import itertools
import math

import pytest

from blackbyrd3d.commands import edit
from blackbyrd3d.commands.base import EdgeReq
from blackbyrd3d.core import geometry as g

BOTH = pytest.mark.parametrize("command", ["fillet", "chamfer"])


@pytest.fixture
def box(env):
    return env[0].add(g.make_box((0, 0, 0), 10, 10, 10), name="Box")


@pytest.fixture
def rect(env):
    return env[0].add(g.make_rectangle((0.0, 0.0, 0.0), (10.0, 10.0, 0.0)),
                      name="Rect")


def _corner_cut(command):
    """How much shorter one right corner of size 1 makes the outline."""
    return 2 - (math.pi / 2 if command == "fillet" else math.sqrt(2))


@BOTH
def test_all_takes_solids_and_polylines_together(env, box, rect, command):
    scene, _sel, _hist, _ctx, proc = env
    proc.run(command)
    assert "All" in proc.keyword_chips()
    proc.provide_text("All")
    proc.click_object(box.id)
    proc.click_object(rect.id)
    proc.provide_text("")
    assert proc.preview_shape("1") is not None
    proc.provide_text("1")
    assert not proc.busy
    solid = scene.get(box.id).shape
    assert g.is_valid(solid) and len(g.faces_of(solid)) == 26
    assert g.curve_length(scene.get(rect.id).shape) == pytest.approx(
        40 - 4 * _corner_cut(command))


@BOTH
def test_all_at_the_second_curve_takes_the_first_ones_corners(
        env, rect, command):
    scene, _sel, _hist, _ctx, proc = env
    proc.run(command)
    proc.click_object(rect.id, at=(8.0, 0.0, 0.0))
    proc.provide_text("All")
    proc.provide_text("1")
    assert not proc.busy
    assert len(g.edges_of(scene.get(rect.id).shape)) == 8


@pytest.mark.parametrize("command",
                         ["fillet", "chamfer", "filletedge", "chamferedge"])
def test_all_after_a_clicked_edge_takes_every_edge(env, box, command):
    scene, _sel, _hist, _ctx, proc = env
    proc.run(command)
    proc.click_edge(box.id, 4)
    proc.provide_text("All")
    assert len(proc.picked_edges()) == 12
    assert not isinstance(proc.request, EdgeReq), "No Enter after All"
    proc.provide_text("1")
    assert not proc.busy
    assert len(g.faces_of(scene.get(box.id).shape)) == 26


def test_all_leaves_smooth_edges_out(env):
    cylinder = g.make_cylinder((0, 0, 0), 5, 10)
    assert len(g.edges_of(cylinder)) == 3
    assert len(g.sharp_edges(cylinder)) == 2
    assert g.sharp_edges(g.fillet_edges(cylinder, 1)) == []


def test_the_radius_on_the_prompt_is_the_one_offered(env, rect):
    scene, _sel, _hist, _ctx, proc = env
    proc.run("fillet")
    proc.provide_text("2")
    proc.provide_text("All")
    proc.click_object(rect.id)
    proc.provide_text("")
    assert proc.request.default == "2"
    proc.provide_text("3")
    assert not proc.busy
    assert edit._FILLET_STICKY["Radius"] == "3"


@BOTH
def test_a_size_that_does_not_fit_changes_nothing(env, box, rect, command):
    scene, _sel, _hist, _ctx, proc = env
    proc.run(command)
    proc.provide_text("All")
    proc.click_object(box.id)
    proc.click_object(rect.id)
    proc.provide_text("")
    proc.provide_text("8")
    assert not proc.busy
    assert g.volume(scene.get(box.id).shape) == pytest.approx(1000)
    assert g.curve_length(scene.get(rect.id).shape) == pytest.approx(40)


def test_a_radius_on_the_prompt_needs_no_second_word(env, rect):
    scene, _sel, _hist, _ctx, proc = env
    proc.run("fillet")
    proc.provide_text("2")
    proc.click_object(rect.id, at=(8.0, 0.0, 0.0))
    proc.provide_text("All")
    assert not proc.busy
    assert len(g.edges_of(scene.get(rect.id).shape)) == 8


@BOTH
def test_all_with_every_edge_let_go_keeps_asking(env, box, command):
    _scene, _sel, _hist, _ctx, proc = env
    proc.run(command)
    proc.click_edge(box.id, 4)
    proc.click_edge(box.id, 4)
    proc.provide_text("All")
    assert isinstance(proc.request, EdgeReq)


@BOTH
def test_a_curve_without_corners_is_said_to_have_none(
        env, monkeypatch, command):
    scene, _sel, _hist, ctx, proc = env
    said = []
    monkeypatch.setattr(ctx, "echo", said.append)
    circle = scene.add(g.make_circle((0, 0, 0), 5), name="Round")
    proc.run(command)
    proc.provide_text("All")
    proc.click_object(circle.id)
    proc.provide_text("")
    proc.provide_text("1")
    assert f"Round: no corner to {command}" in said


CORNERS = pytest.mark.parametrize("corners",
                                  [g.fillet_corners, g.chamfer_corners])


@CORNERS
@pytest.mark.parametrize("rise", [5, 2, -5])
@pytest.mark.parametrize("arc_first", [True, False])
@pytest.mark.parametrize("against", [True, False])
def test_both_corners_of_a_line_and_an_arc(corners, rise, arc_first, against):
    """Both joints of a two-piece outline were read as the same corner, and
    a shallow arc was rounded from outside."""
    line = g.make_line((0, 0, 0), (10, 0, 0))
    ends = [(10, 0, 0), (0, 0, 0)]
    if against:
        ends.reverse()
    arc = g.make_arc_3pt(ends[0], (5, rise, 0), ends[1])
    outline = g.join_curves([arc, line] if arc_first else [line, arc])
    made = corners(outline, 0.5)
    assert g.is_valid(made) and g.is_closed_curve(made)
    assert len(g.edges_of(made)) == 4
    assert g.curve_length(made) < g.curve_length(outline)


@CORNERS
@pytest.mark.parametrize("flips", list(itertools.product((0, 1), repeat=4)))
def test_lines_drawn_either_way_and_joined_lose_every_corner(corners, flips):
    """Joined lines come out of the wire in any order: two of the four
    corners stayed sharp without a word."""
    pts = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]
    sides = []
    for i, flip in enumerate(flips):
        a, b = pts[i], pts[(i + 1) % 4]
        sides.append(g.make_line(b, a) if flip else g.make_line(a, b))
    assert len(g.edges_of(corners(g.join_curves(sides), 1))) == 8
    assert len(g.edges_of(corners(g.join_curves(sides[:3]), 1))) == 5


def test_an_object_called_a_is_not_the_all_keyword(env):
    scene, _sel, _hist, _ctx, proc = env
    scene.add(g.make_line((0, 0, 0), (10, 0, 0)), name="A")
    scene.add(g.make_line((10, 0, 0), (10, 10, 0)), name="B")
    proc.run("fillet")
    proc.provide_text("A")
    assert "second curve" in proc.request.prompt


def _loose_square(scene):
    pts = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]
    return [scene.add(g.make_line(pts[i], pts[(i + 1) % 4]))
            for i in range(4)]


def _all_from(proc, line, command, size="1"):
    proc.run(command)
    proc.click_object(line.id, at=(6.0, 0.0, 0.0))
    proc.provide_text("All")
    proc.provide_text(size)
    assert not proc.busy


@BOTH
def test_all_after_one_loose_line_takes_the_whole_outline(env, command):
    scene, _sel, _hist, _ctx, proc = env
    lines = _loose_square(scene)
    apart = scene.add(g.make_line((20, 0, 0), (30, 0, 0)))
    _all_from(proc, lines[0], command)
    assert {o.id for o in scene.all()} == {lines[0].id, apart.id}
    made = scene.get(lines[0].id).shape
    assert g.is_closed_curve(made) and len(g.edges_of(made)) == 8


@BOTH
def test_an_outline_the_size_does_not_fit_stays_in_pieces(env, command):
    scene, _sel, _hist, _ctx, proc = env
    lines = _loose_square(scene)
    _all_from(proc, lines[0], command, "8")
    assert len(scene.all()) == 4
    assert all(g.curve_length(scene.get(o.id).shape) == pytest.approx(10)
               for o in lines)


def test_the_outline_stops_where_it_branches(env):
    scene, _sel, _hist, _ctx, proc = env
    lines = _loose_square(scene)
    scene.remove(lines[3].id)
    branch = scene.add(g.make_line((10, 10, 0), (20, 20, 0)))
    _all_from(proc, lines[0], "fillet")
    assert {o.id for o in scene.all()} == {lines[0].id, lines[2].id,
                                           branch.id}
    assert len(g.edges_of(scene.get(lines[0].id).shape)) == 3


def test_a_polyline_leaves_the_lines_that_touch_it_alone(env, rect):
    scene, _sel, _hist, _ctx, proc = env
    touching = scene.add(g.make_line((10, 0, 0), (20, 0, 0)))
    _all_from(proc, rect, "fillet")
    assert scene.get(touching.id) is not None
    assert len(g.edges_of(scene.get(rect.id).shape)) == 8
