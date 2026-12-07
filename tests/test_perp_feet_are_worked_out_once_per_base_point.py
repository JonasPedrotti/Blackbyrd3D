"""Perp's feet depend on the base point and the curves, not on the cursor.

Worked out again on every mouse move, the thousands of contour segments of
a survey made the cursor crawl once a rectangle's first corner was set.
Straight edges are solved once per base point, bent ones only where they
reach the cursor, and both still follow a new base point or a changed scene.
"""
import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import snaps
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SnapIndex
from blackbyrd3d.ui.camera import Camera

SIZE = (900, 700)


def _camera():
    cam = Camera()
    cam.set_standard_view("top")
    cam.target = np.zeros(3)
    cam.distance = 60.
    return cam


def _index(scene):
    index = SnapIndex(scene)
    for kind in list(index.types):
        index.types[kind] = kind == "perp"
    return index


def _find(index, cam, point, base_point):
    px, py = cam.project(np.asarray([point], float), *SIZE)[0, :2]
    return index.find(cam, px, py, *SIZE, base_point=base_point)


def _counting(monkeypatch, name):
    calls = []
    original = getattr(snaps, name)

    def counted(*args):
        if not isinstance(args[0], list) or args[0]:
            calls.append(args)
        return original(*args)

    monkeypatch.setattr(snaps, name, counted)
    return calls


def test_moving_the_cursor_reuses_the_feet(monkeypatch):
    calls = _counting(monkeypatch, "_straight_feet")
    scene, cam = Scene(), _camera()
    scene.add(g.make_line((-10, 0, 0), (10, 0, 0)))
    index = _index(scene)
    for x in (1.0, 1.5, 2.0, 3.0):
        hit = _find(index, cam, (x, 0, 0), base_point=(3, 8, 0))
    assert np.allclose(hit[0], (3, 0, 0))
    assert hit.kinds == ["perp"]
    assert len(calls) == 1


def test_a_new_base_point_finds_its_own_foot(monkeypatch):
    calls = _counting(monkeypatch, "_straight_feet")
    scene, cam = Scene(), _camera()
    scene.add(g.make_line((-10, 0, 0), (10, 0, 0)))
    index = _index(scene)
    _find(index, cam, (3, 0, 0), base_point=(3, 8, 0))
    hit = _find(index, cam, (-4, 0, 0), base_point=(-4, 8, 0))
    assert np.allclose(hit[0], (-4, 0, 0))
    assert len(calls) == 2


def test_a_curve_added_meanwhile_has_feet_too():
    scene, cam = Scene(), _camera()
    scene.add(g.make_line((-10, 0, 0), (10, 0, 0)))
    index = _index(scene)
    _find(index, cam, (3, 0, 0), base_point=(3, 8, 0))
    scene.add(g.make_line((-10, 5, 0), (10, 5, 0)))
    hit = _find(index, cam, (3, 5, 0), base_point=(3, 8, 0))
    assert np.allclose(hit[0], (3, 5, 0))


def test_a_circle_still_has_its_feet():
    scene, cam = Scene(), _camera()
    scene.add(g.make_circle((0, 0, 0), 5.0))
    hit = _find(_index(scene), cam, (0, 5, 0), base_point=(0, 9, 0))
    assert hit is not None and "perp" in hit.kinds
    assert np.allclose(hit[0], (0, 5, 0), atol=1e-6)


def test_a_spline_far_from_the_cursor_is_not_asked(monkeypatch):
    calls = _counting(monkeypatch, "_feet_on")
    scene, cam = Scene(), _camera()
    scene.add(g.make_interp_curve([(-10, 0, 0), (0, 2, 0), (10, 0, 0)]))
    scene.add(g.make_interp_curve([(-10, 20, 0), (0, 22, 0), (10, 20, 0)]))
    index = _index(scene)
    hit = _find(index, cam, (0, 2, 0), base_point=(0, 9, 0))
    assert hit is not None and "perp" in hit.kinds
    assert np.allclose(hit[0][:2], (0, 2), atol=1e-3)
    asked_before = len(calls)
    assert 1 <= asked_before < 4
    _find(index, cam, (0.1, 2, 0), base_point=(0, 9, 0))
    assert len(calls) == asked_before
