"""Two objects that run into each other offer, as `int`, the points where
the edges of one pass through the faces of the other."""

import time

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.mesh import MeshShape
from blackbyrd3d.core.scene import Scene

from tests.test_apparent_intersections import _find, _index, _look, _px, _vp


def _snap(scene, world, view="perspective", **on):
    vp = _vp(scene)
    _look(vp, view)
    idx = _index(scene, **(on or {"int": True}))
    return _find(idx, vp, *_px(vp, world))


def _hits(scene, world, **kw):
    snap = _snap(scene, world, **kw)
    return (snap is not None and snap[1] == "int"
            and np.allclose(snap[0], world, atol=1e-6))


def _two_boxes():
    scene = Scene()
    scene.add(g.make_box((-5.0, -5.0, 0.0), 10.0, 10.0, 4.0))
    scene.add(g.make_box((1.0, 1.0, 2.0), 3.0, 3.0, 6.0))
    return scene


@pytest.mark.parametrize("corner", [(1, 1, 4), (4, 1, 4), (4, 4, 4),
                                    (1, 4, 4)])
def test_a_box_standing_in_another_snaps_at_its_four_corners(corner):
    assert _hits(_two_boxes(), corner)


def test_not_with_int_switched_off():
    assert _snap(_two_boxes(), (1, 1, 4), appint=False) is None


def test_boxes_standing_on_the_same_floor():
    scene = Scene()
    scene.add(g.make_box((-5.0, -5.0, 0.0), 10.0, 10.0, 4.0))
    scene.add(g.make_box((2.0, 2.0, 0.0), 10.0, 10.0, 4.0))
    assert _hits(scene, (5.0, 2.0, 4.0))
    assert _hits(scene, (2.0, 5.0, 4.0))
    assert _hits(scene, (5.0, 2.0, 0.0))


def test_a_straight_edge_through_a_cylinder_is_exact():
    scene = Scene()
    scene.add(g.make_cylinder((0.0, 0.0, 0.0), 5.0, 10.0))
    scene.add(g.make_line((-9.0, 3.0, 5.0), (9.0, 3.0, 5.0)))
    assert _hits(scene, (4.0, 3.0, 5.0))
    assert _hits(scene, (-4.0, 3.0, 5.0))


def test_a_round_edge_through_a_flat_face_is_exact():
    scene = Scene()
    scene.add(g.make_cylinder((0.0, 0.0, 0.0), 5.0, 6.0))
    scene.add(g.make_box((3.0, -10.0, -2.0), 10.0, 20.0, 12.0))
    assert _hits(scene, (3.0, 4.0, 6.0))
    assert _hits(scene, (3.0, -4.0, 6.0))


def test_a_curve_through_a_mesh():
    scene = Scene()
    scene.add(MeshShape(np.array([[-5, -5, 1], [5, -5, 1], [5, 5, 1],
                                  [-5, 5, 1]], float),
                        np.array([[0, 1, 2], [0, 2, 3]])))
    scene.add(g.make_line((1.0, 2.0, -4.0), (1.0, 2.0, 6.0)))
    assert _hits(scene, (1.0, 2.0, 1.0))


def test_an_edge_that_stops_short_offers_nothing():
    scene = Scene()
    scene.add(g.make_box((-5.0, -5.0, 0.0), 10.0, 10.0, 4.0))
    scene.add(g.make_line((1.0, 1.0, 4.01), (1.0, 1.0, 9.0)))
    assert _snap(scene, (1.0, 1.0, 4.0)) is None


def test_a_moved_object_snaps_where_it_now_is():
    scene = _two_boxes()
    vp = _vp(scene)
    _look(vp, "perspective")
    idx = _index(scene, int=True)
    assert _find(idx, vp, *_px(vp, (1, 1, 4))) is not None
    top = list(scene.objects.values())[1]
    scene.replace_shape(top.id, g.translate(top.shape, (-3.0, 0.0, 0.0)))
    snap = _find(idx, vp, *_px(vp, (-2, 1, 4)))
    assert snap is not None and np.allclose(snap[0], (-2, 1, 4))
    assert _find(idx, vp, *_px(vp, (4, 1, 4))) is None


def test_a_dense_drawing_stays_quick():
    scene = Scene()
    for i in range(12):
        scene.add(g.make_sphere((i * 0.5, 0.0, 0.0), 4.0))
        scene.add(g.make_box((i * 0.5, 0.0, 0.0), 0.3, 6.0, 6.0))
    vp = _vp(scene)
    _look(vp, "perspective")
    idx = _index(scene, int=True)
    at = _px(vp, (2.0, 0.0, 4.0))
    for obj in scene.objects.values():
        obj.mesh
    _find(idx, vp, *at)
    start = time.perf_counter()
    for _ in range(5):
        _find(idx, vp, *at)
    took = (time.perf_counter() - start) / 5
    print("per move", took)
    assert took < 0.1
