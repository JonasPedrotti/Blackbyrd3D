"""Perp snaps to the edges of a solid, not only to curves.

From a point on a box's bottom edge, the foot on the top edge straight
above it never caught: the perpendicular feet were looked for on curves
alone.
"""
import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SnapIndex
from blackbyrd3d.ui.camera import Camera

SIZE = (900, 700)


def _camera():
    cam = Camera()
    cam.set_standard_view("front")
    cam.target = np.array([10., 0., 5.])
    cam.distance = 60.
    return cam


def _index(scene):
    index = SnapIndex(scene)
    for kind in index.types:
        index.types[kind] = False
    index.types["perp"] = True
    return index


def _find(index, cam, point, **kw):
    px, py = cam.project(np.asarray([point], float), *SIZE)[0, :2]
    return index.find(cam, px, py, *SIZE, **kw)


def test_the_foot_on_a_box_edge_snaps():
    scene, cam = Scene(), _camera()
    scene.add(g.make_box((0, 0, 0), 20, 10, 10))
    hit = _find(_index(scene), cam, (6.5, 0, 10), base_point=(6, 0, 0))
    assert hit is not None
    point, kind = hit
    assert kind == "perp"
    assert np.allclose(point, (6, 0, 10))


def test_the_foot_on_a_surface_edge_snaps():
    scene, cam = Scene(), _camera()
    scene.add(g.planar_face(g.make_rectangle((0, 0, 0), (20, 10, 0))))
    cam.set_standard_view("top")
    hit = _find(_index(scene), cam, (19.5, 4, 0), base_point=(10, 4, 0))
    assert hit is not None
    assert hit[1] == "perp"
    assert np.allclose(hit[0], (20, 4, 0))


def test_a_box_far_from_the_cursor_gives_no_foot():
    scene, cam = Scene(), _camera()
    scene.add(g.make_box((0, 0, 0), 20, 10, 10))
    assert _find(_index(scene), cam, (40, 0, 5), base_point=(6, 0, 0)) is None
