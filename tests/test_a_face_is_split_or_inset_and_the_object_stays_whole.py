"""splitface and insetface cut new edges into one face of a solid or
polysurface (#159). The face comes apart, the object does not: it stays one
solid with the same volume, and a cut that would not part the face, or an
inset too large for it, is refused and leaves the object as it was."""

from __future__ import annotations

import math

import pytest

from blackbyrd3d.core import geometry as g


def _top(shape):
    faces = g.faces_of(shape)
    return max(range(len(faces)), key=lambda i: g.centroid(faces[i])[2])


def _box():
    return g.make_box((0, 0, 0), 10, 10, 5)


def _whole(before, after, faces):
    assert g.shape_kind(after) == "solid"
    assert g.is_valid(after)
    assert len(g.joined_pieces(after)) == 1
    assert len(g.faces_of(after)) == faces
    assert g.volume(after) == pytest.approx(g.volume(before), rel=1e-9)


def test_a_line_above_the_face_splits_it_in_two():
    box = _box()
    out = g.split_face(box, _top(box), [g.make_line((-2, 3, 8), (12, 7, 8))])
    _whole(box, out, 7)


def test_a_circle_on_the_face_cuts_out_a_disc():
    box = _box()
    out = g.split_face(box, _top(box), [g.make_circle((5, 5, 5), 2)])
    _whole(box, out, 7)


@pytest.mark.parametrize("first", ["circle", "inset"])
@pytest.mark.parametrize("height", [5, 8])
def test_the_ring_left_by_a_split_splits_again(first, height):
    """A line across the ring lands on it in two pieces, one each side of
    the hole, and both cut: keeping only one left the ring whole."""
    box = _box()
    if first == "circle":
        once = g.split_face(box, _top(box), [g.make_circle((5, 5, 5), 2)])
    else:
        once = g.inset_face(box, _top(box), 2)
    ring = max(range(len(g.faces_of(once))),
               key=lambda i: (g.centroid(g.faces_of(once)[i])[2],
                              g.surface_area(g.faces_of(once)[i])))
    out = g.split_face(once, ring,
                       [g.make_line((-1, 5, height), (11, 5, height))])
    _whole(box, out, len(g.faces_of(once)) + 1)


def test_a_curved_face_is_split_too():
    cyl = g.make_cylinder((0, 0, 0), 5, 10)
    wall = next(i for i, f in enumerate(g.faces_of(cyl))
                if g.flat_normal(f) is None)
    out = g.split_face(cyl, wall, [g.make_line((0, -8, -1), (0, -8, 11))])
    _whole(cyl, out, 4)


@pytest.mark.parametrize("curve", [
    g.make_line((2, 3, 8), (5, 7, 8)),          # ends inside the face
    g.make_line((20, 3, 8), (30, 7, 8)),        # misses it
])
def test_a_cut_that_does_not_part_the_face_is_refused(curve):
    box = _box()
    with pytest.raises(g.GeometryError):
        g.split_face(box, _top(box), [curve])


def test_an_inset_leaves_a_smaller_face_inside():
    box = _box()
    out = g.inset_face(box, _top(box), 2)
    # the inner face and the ring parted at the corners into four
    # trapezoids, as Blender's inset leaves it
    _whole(box, out, 10)
    areas = sorted(g.surface_area(f) for f in g.faces_of(out))
    assert any(a == pytest.approx(36.0) for a in areas)
    assert sum(a == pytest.approx(16.0) for a in areas) == 4


def test_a_hole_grows_by_the_inset():
    box = g.boolean_difference(_box(), g.make_cylinder((5, 5, -1), 2, 10))
    out = g.inset_face(box, _top(box), 1)
    # four trapezoids round the outside; round the hole one ring
    _whole(box, out, 12)


@pytest.mark.parametrize("distance", [5, 6, 0])
def test_an_inset_the_face_cannot_take_is_refused(distance):
    box = _box()
    with pytest.raises(g.GeometryError):
        g.inset_face(box, _top(box), distance)


def test_a_curved_face_cannot_be_inset():
    cyl = g.make_cylinder((0, 0, 0), 5, 10)
    wall = next(i for i, f in enumerate(g.faces_of(cyl))
                if g.flat_normal(f) is None)
    with pytest.raises(g.GeometryError):
        g.inset_face(cyl, wall, 1)


def test_the_inner_face_pushes_up():
    box = _box()
    out = g.inset_face(box, _top(box), 2)
    inner = next(i for i, f in enumerate(g.faces_of(out))
                 if g.surface_area(f) == pytest.approx(36.0))
    raised = g.push_pull(out, inner, 3)
    assert g.volume(raised) == pytest.approx(500 + 36 * 3)


def test_insetface_command(env):
    scene, sel, hist, ctx, proc = env
    box = scene.add(_box())
    proc.run("insetface")
    proc.click_face(box.id, _top(box.shape))
    proc.provide_text("2")
    _whole(_box(), scene.get(box.id).shape, 10)


def test_insetface_refuses_and_keeps_the_object(env):
    scene, sel, hist, ctx, proc = env
    box = scene.add(_box())
    proc.run("insetface")
    proc.click_face(box.id, _top(box.shape))
    proc.provide_text("7")
    assert len(g.faces_of(scene.get(box.id).shape)) == 6


def test_splitface_command_with_a_drawn_line(env):
    scene, sel, hist, ctx, proc = env
    box = scene.add(_box())
    proc.run("splitface")
    proc.click_face(box.id, _top(box.shape))
    proc.finish_selection()
    proc.provide_text("0,4,5")
    proc.provide_text("10,6,5")
    _whole(_box(), scene.get(box.id).shape, 7)


def test_splitface_command_with_a_curve(env):
    scene, sel, hist, ctx, proc = env
    box = scene.add(_box())
    line = scene.add(g.make_line((-2, 3, 8), (12, 7, 8)))
    proc.run("splitface")
    proc.click_face(box.id, _top(box.shape))
    proc.click_object(line.id)
    proc.finish_selection()
    _whole(_box(), scene.get(box.id).shape, 7)


def test_splitface_takes_the_curves_selected_beforehand(env):
    scene, sel, hist, ctx, proc = env
    box = scene.add(_box())
    a = scene.add(g.make_line((-2, 3, 8), (12, 3, 8)))
    b = scene.add(g.make_line((-2, 7, 8), (12, 7, 8)))
    sel.set([a.id, b.id])
    proc.run("splitface")
    proc.click_face(box.id, _top(box.shape))
    _whole(_box(), scene.get(box.id).shape, 8)
    assert proc.active is None


def _piece(shape, area):
    return next(i for i, f in enumerate(g.faces_of(shape))
                if abs(g.centroid(f)[2] - 5) < 1e-6
                and g.surface_area(f) == pytest.approx(area))


@pytest.mark.parametrize("value", [2.0, -2.0])
def test_the_square_extrudes_a_split_or_inset_face(value):
    """With a neighbour on the same plane the kernel merged the pieces back
    into the old face and handed the solid back as it was."""
    from blackbyrd3d.ui.gumball import Gumball
    box = _box()
    once = g.inset_face(box, _top(box), 2)
    out = Gumball._face_moved(once, _piece(once, 36.0), value, True, True)
    assert g.is_valid(out)
    assert g.volume(out) == pytest.approx(500 + 36 * value)
    once = g.split_face(box, _top(box), [g.make_line((0, 5, 5), (10, 5, 5))])
    out = Gumball._face_moved(once, _piece(once, 50.0), value, True, True)
    assert g.is_valid(out)
    assert g.volume(out) == pytest.approx(500 + 50 * value)


@pytest.mark.parametrize("value", [2.0, -2.0])
def test_the_arrow_moves_and_never_extrudes(value):
    """The arrow moves the face and the faces beside lean: a half tips the
    other half (a wedge, not a block), an inset lifts into a frustum on its
    trapezoids. A disc's ring cannot lean, so the disc stays where it is
    rather than growing walls."""
    from blackbyrd3d.ui.gumball import Gumball
    box = _box()
    once = g.split_face(box, _top(box), [g.make_line((0, 5, 5), (10, 5, 5))])
    out = Gumball._face_moved(once, _piece(once, 50.0), value, True, False)
    assert len(g.faces_of(out)) == len(g.faces_of(once))
    assert g.volume(out) == pytest.approx(500 + 75 * value)
    once = g.inset_face(box, _top(box), 2)
    out = Gumball._face_moved(once, _piece(once, 36.0), value, True, False)
    assert len(g.faces_of(out)) == len(g.faces_of(once))
    # prismatoid: h/6 (10x10 + 6x6 + 4 * 8x8)
    assert g.volume(out) == pytest.approx(500 + value / 6 * 392)
    once = g.split_face(box, _top(box), [g.make_circle((5, 5, 5), 2)])
    disc = _piece(once, math.pi * 4)
    with pytest.raises(g.GeometryError):
        Gumball._face_moved(once, disc, value, True, False)


def test_splitface_asks_for_lines_until_the_ring_comes_apart(env):
    """One line from the box's edge to the circle leaves the ring in one
    piece: the command asks for the next, and the second parts it."""
    scene, sel, hist, ctx, proc = env
    once = g.split_face(_box(), _top(_box()), [g.make_circle((5, 5, 5), 2)])
    box = scene.add(once)
    ring = max(range(len(g.faces_of(once))),
               key=lambda i: (g.centroid(g.faces_of(once)[i])[2],
                              g.surface_area(g.faces_of(once)[i])))
    proc.run("splitface")
    proc.click_face(box.id, ring)
    proc.finish_selection()
    proc.provide_text("0,5,5")
    proc.provide_text("3,5,5")
    assert len(g.faces_of(scene.get(box.id).shape)) == 7
    assert proc.active is not None
    proc.provide_text("7,5,5")
    proc.provide_text("10,5,5")
    _whole(_box(), scene.get(box.id).shape, 8)
    assert proc.active is None


@pytest.mark.parametrize("ctrl", [False, True])
@pytest.mark.parametrize("value", [3.0, -2.0])
def test_a_held_inset_face_has_the_square_that_extrudes_it(monkeypatch, ctrl,
                                                          value):
    """One held flat face gets the face gumball with Ctrl or without: its
    box extrudes, its arrow only moves."""
    from tests.test_a_held_face_or_edge_gets_a_whole_gumball import (
        NONE, _holding)
    monkeypatch.setattr("blackbyrd3d.ui.gumball._ctrl_down", lambda: ctrl)
    box = _box()
    once = g.inset_face(box, _top(box), 2)
    gb, vp, obj = _holding(once, "face", _piece(once, 36.0))
    assert ("ext", 2) in gb.handles()
    assert gb.begin_drag(("ext", 2), 5.0, 10.0, NONE)
    gb.apply_scalar(value)
    gb.end_drag()
    out = vp.scene.get(obj.id).shape
    assert g.is_valid(out)
    assert g.volume(out) == pytest.approx(500 + 36 * value)

    gb, vp, obj = _holding(once, "face", _piece(once, 36.0))
    assert gb.begin_drag(("move", 2), 5.0, 10.0, NONE)
    gb.apply_scalar(value)
    gb.end_drag()
    moved = vp.scene.get(obj.id).shape
    assert len(g.faces_of(moved)) == len(g.faces_of(once))
    assert g.volume(moved) == pytest.approx(500 + value / 6 * 392)


def test_an_inset_face_slides_within_its_ring():
    box = _box()
    once = g.inset_face(box, _top(box), 2)
    from blackbyrd3d.ui.gumball import Gumball
    out = Gumball._parts_moved(once, [_piece(once, 36.0)], [], [],
                               (1.0, 0.0, 0.0))
    assert g.is_valid(out)
    assert g.volume(out) == pytest.approx(500.0)


def test_a_box_with_a_hole_away_from_the_origin_insets():
    """There the general splitter spoils the solid beside the hole, so the
    face alone is split."""
    x, y = 70, -90
    holed = g.boolean_difference(g.make_box((x, y, 0), 40, 30, 20),
                                 g.make_cylinder((x + 20, y + 15, -1), 6, 22))
    out = g.inset_face(holed, _top(holed), 2)
    assert g.is_valid(out) and len(g.faces_of(out)) == 12
    assert g.volume(out) == pytest.approx(g.volume(holed))


def test_a_ring_with_a_square_hole_insets():
    """The kernel offset a ring with a square hole to nothing in one go,
    so each outline is drawn on its own."""
    box = g.make_box((0, 0, 0), 40, 30, 20)
    once = g.split_face(box, _top(box), [g.make_polyline(
        [(6, 6, 20), (34, 6, 20), (34, 24, 20), (6, 24, 20)], closed=True)])
    ring = max((i for i, f in enumerate(g.faces_of(once))
                if g.centroid(f)[2] == pytest.approx(20)),
               key=lambda i: g.surface_area(g.faces_of(once)[i]))
    out = g.inset_face(once, ring, 1)
    assert g.is_valid(out)
    assert g.volume(out) == pytest.approx(g.volume(box))
    with pytest.raises(g.GeometryError):
        g.inset_face(once, ring, 3)


def _twice_inset():
    """A 40 by 30 lid inset by 4, its middle by 4 again; with the faces
    to pull: one trapezoid of the outer ring, one of the middle ring, and
    the centre."""
    box = g.make_box((0, 0, 0), 40, 30, 20)

    def near(shape, at):
        return min((i for i, f in enumerate(g.faces_of(shape))
                    if g.centroid(f)[2] == pytest.approx(20)),
                   key=lambda i: math.dist(g.centroid(g.faces_of(shape)[i]),
                                           at))

    once = g.inset_face(box, _top(box), 4)
    twice = g.inset_face(once, near(once, (20, 15, 20)), 4)
    return twice, [near(twice, (20, 28, 20)), near(twice, (20, 24, 20)),
                   near(twice, (20, 15, 20))]


@pytest.mark.parametrize("ctrl", [False, True])
@pytest.mark.parametrize("which", [0, 1, 2])
@pytest.mark.parametrize("value", [2.0, -2.0])
def test_every_ring_of_a_twice_inset_face_extrudes(
        monkeypatch, ctrl, which, value):
    """Moving the outer ring took the whole lid down with it, the middle
    ring and the centre too, which do not even touch it; the square
    extrudes each ring on its own."""
    from tests.test_a_held_face_or_edge_gets_a_whole_gumball import (
        NONE, _holding)
    monkeypatch.setattr("blackbyrd3d.ui.gumball._ctrl_down", lambda: ctrl)
    shape, tops = _twice_inset()
    face = tops[which]
    area = g.surface_area(g.faces_of(shape)[face])
    gb, vp, obj = _holding(shape, "face", face)
    assert gb.begin_drag(("ext", 2), 5.0, 10.0, NONE)
    gb.apply_scalar(value)
    gb.end_drag()
    out = vp.scene.get(obj.id).shape
    assert g.is_valid(out)
    assert g.volume(out) - g.volume(shape) == pytest.approx(area * value)


def test_moving_the_outer_ring_leaves_the_faces_it_does_not_touch():
    from blackbyrd3d.ui.gumball import Gumball
    shape, tops = _twice_inset()
    centre = g.centroid(g.faces_of(shape)[tops[2]])
    try:
        out = Gumball._face_moved(shape, tops[0], -2.0, True, False)
    except g.GeometryError:
        return
    assert any(math.dist(g.centroid(f), centre) < 1e-6
               for f in g.faces_of(out))


@pytest.mark.parametrize("ctrl", [False, True])
@pytest.mark.parametrize("which", [1, 2])
@pytest.mark.parametrize("value", [3.0, -3.0])
def test_the_arrow_moves_faces_of_a_twice_inset_lid(monkeypatch, ctrl, which,
                                                    value):
    """The centre and a trapezoid of the middle ring move with the arrow;
    the faces round them lean, nothing grows walls."""
    from tests.test_a_held_face_or_edge_gets_a_whole_gumball import (
        NONE, _holding)
    monkeypatch.setattr("blackbyrd3d.ui.gumball._ctrl_down", lambda: ctrl)
    shape, tops = _twice_inset()
    gb, vp, obj = _holding(shape, "face", tops[which])
    assert gb.begin_drag(("move", 2), 5.0, 10.0, NONE)
    gb.apply_scalar(value)
    gb.end_drag()
    out = vp.scene.get(obj.id).shape
    assert g.is_valid(out)
    assert g.volume(out) * value > g.volume(shape) * value
