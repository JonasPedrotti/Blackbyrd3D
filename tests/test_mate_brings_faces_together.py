import numpy as np

import pytest

from blackbyrd3d.commands.base import OptionReq, SelectReq
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import mating
from blackbyrd3d.core.mating import matrix as mate_matrix


def _frame(shape, pick):
    for face in g.faces_of(shape):
        frame = g.mate_frame(face)
        if frame and pick(frame):
            return frame
    raise AssertionError("no such face")


def _moved(frame, m):
    kind, p, d = frame
    p = m[:3, :3] @ np.asarray(p) + m[:3, 3]
    return kind, p, m[:3, :3] @ np.asarray(d)


def test_flat_faces_end_up_on_each_other_offset_apart():
    box = g.rotate(g.make_box((40, 10, 30), 10, 10, 10), (45, 15, 35),
                   (1, 1, 0), 30)
    floor = g.make_box((0, 0, -5), 100, 100, 5)
    top = _frame(floor, lambda f: f[0] == "plane" and f[2][2] > 0.9)
    side = _frame(box, lambda f: f[0] == "plane")
    for offset, flip, sign in ((0.0, False, -1), (10.0, False, -1),
                               (0.0, True, 1)):
        _k, p, n = _moved(side, mate_matrix(side, top, flip, offset))
        assert np.allclose(n, (0, 0, sign), atol=1e-9)
        assert abs(p[2] - offset) < 1e-9


def test_round_faces_end_up_on_one_axis_without_sliding_along_it():
    pin = g.rotate(g.make_cylinder((50, 20, 7), 4, 20), (50, 20, 7),
                   (1, 0, 0), 20)
    bore = g.make_cylinder((0, 0, 0), 4, 10)
    pin_side = _frame(pin, lambda f: f[0] == "axis")
    bore_side = _frame(bore, lambda f: f[0] == "axis")
    m = mate_matrix(pin_side, bore_side)
    _k, p, d = _moved(pin_side, m)
    assert abs(abs(d[2]) - 1) < 1e-9
    assert np.allclose(p[:2], (0, 0), atol=1e-9)
    assert abs(p[2] - pin_side[1][2]) < 1e-9
    _k, _p, d = _moved(pin_side, mate_matrix(pin_side, bore_side, flip=True))
    assert d[2] < 0


def _as_nurbs(shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    return BRepBuilderAPI_NurbsConvert(shape, True).Shape()


def test_nurbs_faces_offer_what_their_form_does_also_far_from_home():
    """Every face of a Rhino file may come in as a NURBS."""
    far = (683879000.0, 5140940000.0, 1395000.0)
    for at in ((0.0, 0.0, 0.0), far):
        for f in g.faces_of(_as_nurbs(g.make_box(at, 10, 10, 10))):
            kind, p, n = g.mate_frame(f)
            assert kind == "plane"
            out = np.asarray(p) - (np.asarray(at) + 5)
            assert np.allclose(np.asarray(n) * 5, out, atol=1e-5)
        frames = [g.mate_frame(f) for f in g.faces_of(
            _as_nurbs(g.make_cylinder(at, 4, 10)))]
        axis = [f for f in frames if f[0] == "axis"]
        assert len(axis) == 1
        assert np.allclose(axis[0][1][:2], at[:2], atol=1e-3)
        assert abs(abs(axis[0][2][2]) - 1) < 1e-6


def _sphere_and_box(env):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
    scene, sel, _hist, _ctx, proc = env
    ball = scene.add(BRepPrimAPI_MakeSphere(5.0).Shape())
    box = scene.add(g.make_box((20, 0, 0), 10, 10, 10))
    proc.run("mate")
    return scene, sel, proc, ball, box


def test_a_face_mate_cannot_use_asks_again_and_never_lights(env):
    _scene, _sel, proc, ball, box = _sphere_and_box(env)
    assert not proc.accepts_part(ball.id, "face", 0)
    assert proc.accepts_part(box.id, "face", 0)
    proc.click_part(ball.id, "face", 0)
    assert proc.busy and proc.request.want_part
    proc.click_part(box.id, "face", 0)
    assert proc.request.marked == ((box.id, "face", 0),)


def test_escape_after_the_first_face_lets_go_of_it(env):
    _scene, sel, proc, _ball, box = _sphere_and_box(env)
    proc.click_part(box.id, "face", 0)
    assert sel.subobjects
    proc.cancel()
    assert not sel.subobjects


def test_the_glide_starts_where_the_part_was_and_lands_where_it_goes():
    from blackbyrd3d.commands.mate import glide_pose
    pin = g.make_cylinder((50, 20, 7), 4, 20)
    bore = g.rotate(g.make_cylinder((0, 0, 0), 4, 10), (0, 0, 0),
                    (1, 0, 0), 90)
    side = _frame(pin, lambda f: f[0] == "axis")
    after = mate_matrix(side, _frame(bore, lambda f: f[0] == "axis"),
                        flip=True)
    before = np.eye(4)
    assert np.allclose(glide_pose(before, after, side[1], 0.0), before)
    assert np.allclose(glide_pose(before, after, side[1], 1.0), after)
    half = glide_pose(before, after, side[1], 0.5)
    assert np.allclose(half[:3, :3] @ half[:3, :3].T, np.eye(3))
    flipped = np.diag([1.0, -1.0, -1.0, 1.0])
    assert np.allclose(glide_pose(before, flipped, (0, 0, 0), 1.0), flipped)


# -- edges, corners, angle, copies, locked targets ------------------------

def _screw(at=(100.0, 0.0, 50.0)):
    """Head 4 high on a shank 10 long, pointing down from `at`."""
    x, y, z = at
    return g.boolean_union(g.make_cylinder((x, y, z), 4, 4),
                           g.make_cylinder((x, y, z - 10), 2, 10))


def _plate(holes=((10, 10), (30, 10), (50, 10))):
    plate = g.make_box((0, 0, 0), 60, 20, 6)
    for x, y in holes:
        plate = g.boolean_difference(plate,
                                     g.make_cylinder((x, y, -1), 2, 20))
    return plate


def _edge(shape, kind, at):
    """Index of the edge offering `kind` at `at`."""
    for i in range(len(g.edges_of(shape))):
        for f in mating.offers(shape, "edge", i):
            if f[0] == kind and np.allclose(f[1], at, atol=1e-6):
                return i
    raise AssertionError("no such edge")


def _shank_rim(shape, at=(100.0, 0.0, 50.0)):
    for i in range(len(g.edges_of(shape))):
        for f in mating.offers(shape, "edge", i):
            if (f[0] == "circle" and np.allclose(f[1], at, atol=1e-6)
                    and np.isclose(g.curve_length(g.edges_of(shape)[i]),
                                   4 * np.pi)):
                return i
    raise AssertionError("no rim")


def _seated(env, **plate):
    scene, _sel, _hist, _ctx, proc = env
    screw = scene.add(_screw())
    plate = scene.add(_plate(**plate))
    proc.run("mate")
    proc.click_part(screw.id, "edge", _shank_rim(screw.shape))
    proc.click_part(plate.id, "edge", _edge(plate.shape, "circle",
                                            (10, 10, 6)))
    return scene, proc, screw.id, plate


def test_a_screw_sits_in_its_hole_by_two_round_edges(env):
    scene, proc, screw, _plate_ = _seated(env)
    assert isinstance(proc.request, OptionReq)
    assert proc.request.options == ["Flip", "Offset", "Angle", "Done"]
    proc.provide_text("")
    assert not proc.busy
    lo, hi = np.array(scene.get(screw).bbox())
    assert np.allclose(lo, (6, 6, -4), atol=1e-3)
    assert np.allclose(hi, (14, 14, 10), atol=1e-3)


def _copying(env, *holes):
    """Mate with Copy=Yes, answered before the place it goes to."""
    scene, _sel, _hist, _ctx, proc = env
    screw, plate = scene.add(_screw()), scene.add(_plate())
    proc.run("mate")
    proc.click_part(screw.id, "edge", _shank_rim(screw.shape))
    proc.provide_text("Copy=Yes")
    for at in holes:
        proc.click_part(plate.id, "edge", _edge(plate.shape, "circle", at))
    return scene, proc, screw, plate


def _copies_of(scene, *others):
    return [o for o in scene.all() if o.id not in [x.id for x in others]]


def test_copy_leaves_the_part_and_puts_one_in_every_hole_clicked(env):
    scene, proc, screw, plate = _copying(env, (10, 10, 6), (30, 10, 6))
    second = _edge(plate.shape, "circle", (30, 10, 6))
    assert not proc.accepts_part(plate.id, "edge", second)
    proc.click_part(plate.id, "edge",
                    _edge(plate.shape, "circle", (50, 10, 6)))
    proc.provide_text("")
    assert not proc.busy
    assert scene.get(screw.id).bbox()[0][0] == pytest.approx(96, abs=1e-3)
    copies = _copies_of(scene, screw, plate)
    middles = sorted(np.mean(o.bbox(), axis=0)[0] for o in copies)
    assert np.allclose(middles, (10, 30, 50), atol=1e-3)
    assert all(g.volume(o.shape) == pytest.approx(g.volume(screw.shape))
               for o in copies)


def test_a_hole_from_below_takes_the_copy_the_other_way_up(env):
    scene, proc, screw, plate = _copying(env, (30, 10, 0))
    proc.provide_text("Done")
    (copy,) = _copies_of(scene, screw, plate)
    lo, hi = np.array(copy.bbox())
    assert np.allclose((lo[2], hi[2]), (-4, 10), atol=1e-3)


def test_offset_and_flip_hold_for_every_copy_also_later_ones(env):
    scene, proc, screw, plate = _copying(env, (10, 10, 6), (30, 10, 6))
    proc.provide_text("Offset")
    proc.provide_text("3")
    proc.click_part(plate.id, "edge",
                    _edge(plate.shape, "circle", (50, 10, 6)))
    proc.provide_text("")
    tops = [o.bbox()[1][2] for o in _copies_of(scene, screw, plate)]
    assert np.allclose(tops, 13, atol=1e-3) and len(tops) == 3


def test_escape_takes_the_copies_away(env):
    scene, proc, screw, plate = _copying(env, (10, 10, 6), (30, 10, 6))
    assert len(scene.all()) == 4
    proc.cancel()
    assert {o.id for o in scene.all()} == {screw.id, plate.id}


def test_copies_of_a_group_are_a_group_of_their_own(env):
    scene, _sel, _hist, _ctx, proc = env
    screw, plate = scene.add(_screw()), scene.add(_plate())
    cap = scene.add(g.make_box((98, -2, 54), 4, 4, 1))
    for o in (screw, cap):
        scene.update(o.id, group_id="g1")
    proc.run("mate")
    proc.provide_text("Copy=Yes")
    proc.click_part(screw.id, "edge", _shank_rim(screw.shape))
    for x in (10, 30):
        proc.click_part(plate.id, "edge",
                        _edge(plate.shape, "circle", (x, 10, 6)))
    proc.provide_text("")
    groups = {}
    for o in scene.all():
        groups.setdefault(o.group_id, []).append(o.id)
    assert sorted(len(v) for k, v in groups.items() if k) == [2, 2, 2]


def test_a_corner_goes_to_a_corner_without_turning(env):
    scene, _sel, _hist, _ctx, proc = env
    a = scene.add(g.make_box((0, 0, 0), 2, 2, 2))
    b = scene.add(g.rotate(g.make_box((20, 0, 0), 5, 5, 5), (20, 0, 0),
                           (0, 0, 1), 30))
    corner = g.vertex_points(b.shape)[0]
    start = g.vertex_points(a.shape).index(min(g.vertex_points(a.shape)))
    proc.run("mate")
    proc.click_part(a.id, "vertex", start)
    proc.click_part(b.id, "vertex", 0)
    assert "Angle" not in proc.request.options
    proc.provide_text("")
    lo, hi = np.array(scene.get(a.id).bbox())
    assert np.allclose(lo, corner, atol=1e-5)
    assert np.allclose(hi - lo, 2, atol=1e-5)


def test_an_edge_gives_the_stop_nearest_the_click():
    box = g.make_box((0, 0, 0), 10, 10, 10)
    i = _edge(box, "point", (5, 0, 0))
    found = mating.offers(box, "edge", i)
    for at, want in (((1, 0, 0), 0), ((4.5, 0, 0), 5), ((9.5, 0, 0), 10)):
        assert mating.nearest(found, at)[1][0] == pytest.approx(want)
    assert mating.nearest(found, None)[1][0] == pytest.approx(5)


def test_angle_turns_the_part_about_the_seat(env):
    scene, _sel, _hist, _ctx, proc = env
    bar = scene.add(g.make_box((100, 0, 0), 10, 2, 2))
    floor = scene.add(g.make_box((0, 0, -5), 50, 50, 5))
    under = next(i for i, f in enumerate(g.faces_of(bar.shape))
                 if g.mate_frame(f)[2][2] < -0.9)
    top = next(i for i, f in enumerate(g.faces_of(floor.shape))
               if g.mate_frame(f)[2][2] > 0.9)
    proc.run("mate")
    proc.click_part(bar.id, "face", under)
    proc.click_part(floor.id, "face", top)
    proc.provide_text("Angle")
    proc.provide_text("90")
    assert "Angle=90" in proc.request.prompt
    proc.provide_text("")
    lo, hi = np.array(scene.get(bar.id).bbox())
    assert np.allclose(hi - lo, (2, 10, 2), atol=1e-5)
    assert np.allclose((lo + hi) / 2, (105, 1, 1), atol=1e-5)


def test_a_locked_part_is_a_target_but_never_moves(env):
    scene, _sel, _hist, _ctx, proc = env
    screw, plate = scene.add(_screw()), scene.add(_plate())
    scene.update(plate.id, locked=True)
    hole = _edge(plate.shape, "circle", (10, 10, 6))
    proc.run("mate")
    assert not proc.accepts_part(plate.id, "edge", hole)
    proc.click_part(plate.id, "edge", hole)
    assert proc.request.marked == ()
    proc.click_part(screw.id, "edge", _shank_rim(screw.shape))
    assert proc.accepts_part(plate.id, "edge", hole)
    proc.click_part(plate.id, "edge", hole)
    proc.provide_text("")
    assert scene.get(screw.id).bbox()[0][0] == pytest.approx(6, abs=1e-3)


def test_flat_and_round_do_not_go_together_and_the_prompt_stands(env):
    scene, _sel, _hist, _ctx, proc = env
    box = scene.add(g.make_box((50, 0, 0), 5, 5, 5))
    pin = scene.add(g.make_cylinder((0, 0, 0), 4, 10))
    side = next(i for i, f in enumerate(g.faces_of(pin.shape))
                if g.mate_frame(f)[0] == "axis")
    proc.run("mate")
    proc.click_part(box.id, "face", 0)
    assert not proc.accepts_part(pin.id, "face", side)
    proc.click_part(pin.id, "face", side)
    assert isinstance(proc.request, SelectReq)
    assert proc.request.marked == ((box.id, "face", 0),)


def test_a_point_lands_on_a_face_or_an_axis_the_short_way():
    point = ("point", (3.0, 4.0, 9.0), None)
    floor = ("plane", (50.0, 50.0, 0.0), (0.0, 0.0, 1.0))
    axis = ("axis", (0.0, 0.0, -7.0), (0.0, 0.0, 1.0))
    ring = ("ring", (1.0, 2.0, 3.0), (0.0, 0.0, 1.0))
    for target, offset, want in ((floor, 0, (3, 4, 0)), (floor, 2, (3, 4, 2)),
                                 (axis, 0, (0, 0, 9)), (ring, 0, (1, 2, 3))):
        m = mate_matrix(point, target, offset=offset)
        assert np.allclose(m @ (3, 4, 9, 1), (*want, 1))
        assert np.allclose(m[:3, :3], np.eye(3))


def test_round_edges_of_nurbs_are_round():
    screw = _as_nurbs(_screw())
    kinds = [f[0] for i in range(len(g.edges_of(screw)))
             for f in mating.offers(screw, "edge", i)]
    assert kinds.count("circle") >= 3


def test_a_seam_is_not_an_edge_of_the_part():
    pin = g.make_cylinder((0, 0, 0), 4, 10)
    edges, corners = mating.seams(pin)
    assert len(edges) == 1 and len(corners) == 2
    assert mating.seams(g.make_box((0, 0, 0), 1, 1, 1)) == (set(), set())


def test_copies_are_in_sight_at_once_and_each_glides_on_its_own():
    from types import SimpleNamespace

    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication

    from blackbyrd3d.commands.mate import _Copy
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.core.selection import SelectionManager
    QApplication.instance() or QApplication([])
    scene = Scene()
    ctx = SimpleNamespace(scene=scene, selection=SelectionManager(scene),
                          window=QObject())
    part = scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    assert part.mesh is not None
    copies = []
    for x in (50.0, 80.0):
        m = np.eye(4)
        m[0, 3] = x
        copies.append(_Copy(ctx, [part], (0, 0, 0), None))
        copies[-1].put(m)
        made = scene.get(copies[-1].ids[0])
        assert made.mesh_ready
        assert made.bbox()[0][0] == pytest.approx(x, abs=1e-5)
    live = ctx.selection.live_preview
    assert set(live) == {c.ids[0] for c in copies}
    for copy, x in zip(copies, (50.0, 80.0)):     # drawn near the original
        assert live[copy.ids[0]][0, 3] < -x * 0.9
    copies[0].remove()
    assert set(ctx.selection.live_preview) == {copies[1].ids[0]}
    copies[1].glide.stop()
    assert ctx.selection.live_preview is None
