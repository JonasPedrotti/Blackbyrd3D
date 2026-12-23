"""Seam makes weld seams: from picked edges joined end to end, from curves
drawn on the parts, or from where two parts touch with air beside them."""

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import weld


def _seams(scene):
    return weld.seams(scene)


def _done(proc):
    proc.provide_text("")


def test_edges_that_meet_become_one_seam(env):
    scene, sel, _, _, proc = env
    box = scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    edges = g.edges_of(box.shape)
    corner = [i for i, e in enumerate(edges)
              if all(p[2] == pytest.approx(0) for p in g.sample_curve(e, 3))]
    ends = [set(map(tuple, g.sample_curve(edges[i], 2))) for i in corner]
    second = next(i for i, e in zip(corner[1:], ends[1:]) if e & ends[0])
    proc.run("seam")
    proc.click_edge(box.id, corner[0])
    proc.click_edge(box.id, second)
    proc.provide_text("")
    _done(proc)
    (seam,) = _seams(scene)
    assert g.curve_length(seam.shape) == pytest.approx(20)
    assert scene.layers.get(seam.layer_id).name == "Seams"
    assert not proc.busy


def _start(seam):
    return g.sample_curve(seam.shape, 2)[0]


def test_a_drawn_curve_becomes_a_seam_and_a_click_turns_it_round(env):
    scene, sel, _, _, proc = env
    line = scene.add(g.make_line((0, 0, 0), (5, 0, 0)))
    sel.set([line.id])
    proc.run("seam")
    proc.click_object(line.id)
    _done(proc)
    (seam,) = _seams(scene)
    assert seam.id == line.id
    assert _start(seam) == pytest.approx((5, 0, 0))


def test_seams_selected_beforehand_are_turned_round_by_a_click(env):
    scene, sel, _, _, proc = env
    line = scene.add(g.make_line((0, 0, 0), (5, 0, 0)))
    sel.set([line.id])
    proc.run("seam")
    _done(proc)
    other = scene.add(g.make_line((0, 1, 0), (5, 1, 0)))
    sel.set([line.id])
    proc.run("seam")
    proc.click_object(other.id)         # not a seam: not taken
    proc.click_object(line.id)
    proc.click_object(line.id)
    _done(proc)
    assert not proc.busy
    assert _start(scene.get(line.id)) == pytest.approx((0, 0, 0))
    assert not weld.is_seam(scene.get(other.id))


def test_touching_parts_give_the_seams_in_the_open(env):
    scene, sel, _, _, proc = env
    base = scene.add(g.make_box((0, 0, 0), 20, 20, 5))
    post = scene.add(g.make_cylinder((10, 10, 5), 3, 10))
    proc.run("seam")
    proc.provide_text("Touching")
    proc.click_object(base.id)
    proc.click_object(post.id)
    proc.finish_selection()
    _done(proc)
    (seam,) = _seams(scene)
    assert g.is_closed_curve(seam.shape)
    assert g.curve_length(seam.shape) == pytest.approx(2 * 3.14159265 * 3,
                                                       rel=1e-3)


def test_the_same_seam_is_not_made_twice(env):
    scene, sel, _, _, proc = env
    base = scene.add(g.make_box((0, 0, 0), 20, 20, 5))
    post = scene.add(g.make_cylinder((10, 10, 5), 3, 10))
    for _ in range(2):
        proc.run("seam")
        proc.provide_text("Touching")
        proc.click_object(base.id)
        proc.click_object(post.id)
        proc.finish_selection()
        if proc.busy:
            _done(proc)
    assert len(_seams(scene)) == 1


def test_a_line_buried_between_two_parts_is_no_seam():
    plate = g.boolean_difference(g.make_box((0, 0, 0), 30, 30, 10),
                                 g.make_box((10, 10, 5), 10, 10, 5))
    block = g.make_box((10, 10, 5), 10, 10, 10)
    found = weld.touching(plate, block)
    lengths = sorted(g.curve_length(c) for c in found)
    assert lengths == pytest.approx([40])
    assert all(p[2] == pytest.approx(10)
               for c in found for p in g.sample_curve(c, 5))


def _pipe(z, length):
    outer = g.make_cylinder((0, 0, z), 25.4, length)
    return g.boolean_difference(outer, g.make_cylinder((0, 0, z - 1), 24.2,
                                                       length + 2))


def test_pipes_end_to_end_have_their_seam_outside_not_in_the_bore():
    found = weld.touching(_pipe(0, 100), _pipe(100, 100))
    lengths = [g.curve_length(c) for c in found]
    assert lengths == pytest.approx([2 * 3.14159265 * 25.4], rel=1e-3)


def test_a_pipe_a_hair_off_the_other_still_meets_it():
    found = weld.touching(_pipe(0, 100), _pipe(100.05, 100))
    assert len(found) == 1
