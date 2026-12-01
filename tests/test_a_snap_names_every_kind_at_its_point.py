"""The snap readout names every snap that lands on the point.

A midpoint that is also the foot of a perpendicular was called just Mid,
so there was no telling that Perp held there too. Now it reads "Mid, Perp".
"""
import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SnapIndex
from blackbyrd3d.ui.camera import Camera
from blackbyrd3d.ui.viewport import _snap_name

SIZE = (900, 700)


def _camera():
    cam = Camera()
    cam.set_standard_view("top")
    cam.target = np.zeros(3)
    cam.distance = 60.
    return cam


def _find(index, cam, point, **kw):
    px, py = cam.project(np.asarray([point], float), *SIZE)[0, :2]
    return index.find(cam, px, py, *SIZE, **kw)


def _index(scene):
    index = SnapIndex(scene)
    for kind in ("end", "mid", "perp", "int"):
        index.types[kind] = True
    return index


def test_a_midpoint_that_is_also_perpendicular_names_both():
    scene, cam = Scene(), _camera()
    scene.add(g.make_line((-10, 0, 0), (10, 0, 0)))
    hit = _find(_index(scene), cam, (0, 0, 0), base_point=(0, 8, 0))
    assert hit is not None
    point, kind = hit
    assert np.allclose(point, (0, 0, 0))
    assert kind == "mid"
    assert hit.kinds == ["mid", "perp"]
    assert _snap_name(hit) == "Mid, Perp"


def test_ends_that_meet_are_one_end_and_an_intersection():
    scene, cam = Scene(), _camera()
    scene.add(g.make_line((0, 0, 0), (10, 0, 0)))
    scene.add(g.make_line((0, 0, 0), (0, 10, 0)))
    hit = _find(_index(scene), cam, (0, 0, 0))
    assert _snap_name(hit) == "End, Int"


def test_a_lone_snap_keeps_its_one_name():
    scene, cam = Scene(), _camera()
    scene.add(g.make_line((-10, 0, 0), (10, 0, 0)))
    hit = _find(_index(scene), cam, (0, 0, 0), base_point=(3, 8, 0))
    assert _snap_name(hit) == "Mid"
    assert _snap_name(((0, 0, 0), "end")) == "End"
