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
