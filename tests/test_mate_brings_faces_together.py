import numpy as np

from blackbyrd3d.commands.transform import mate_matrix
from blackbyrd3d.core import geometry as g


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
    assert not proc.accepts_part(ball.id, 0)
    assert proc.accepts_part(box.id, 0)
    proc.click_face(ball.id, 0)
    assert proc.busy and proc.request.want_face
    proc.click_face(box.id, 0)
    assert proc.request.marked == ((box.id, "face", 0),)


def test_escape_after_the_first_face_lets_go_of_it(env):
    _scene, sel, proc, _ball, box = _sphere_and_box(env)
    proc.click_face(box.id, 0)
    assert sel.subobjects
    proc.cancel()
    assert not sel.subobjects


def test_the_glide_starts_where_the_part_was_and_lands_where_it_goes():
    from blackbyrd3d.commands.transform import glide_pose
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
