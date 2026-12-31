"""Snapping near clipping planes and in big scans: the same answers as ever,
without the work that held up the cursor."""

import threading

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import snaps as snaps_module
from blackbyrd3d.core.pointcloud import PointCloudShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SnapIndex, _section_of
from blackbyrd3d.ui.camera import Camera

W, H = 900, 700


def _camera(target, view="top", distance=30.0):
    cam = Camera()
    if view:
        cam.set_standard_view(view)
    cam.target = np.asarray(target, float)
    cam.distance = distance
    return cam


def _scan(n=60_000):
    rng = np.random.default_rng(3)
    return PointCloudShape(rng.random((n, 3)) * [20, 20, 5])


def _join_warm_up():
    for thread in threading.enumerate():
        if thread.name == "cloud-snap-index":
            thread.join(30)


def test_a_hidden_scan_is_not_indexed():
    scene = Scene()
    index = SnapIndex(scene)
    index.types["point"] = False
    obj = scene.add(_scan())
    _join_warm_up()
    assert obj.shape._index is None
    index.types["point"] = True
    obj.visible = False
    scene.revision += 1
    index._warm_clouds()
    _join_warm_up()
    assert obj.shape._index is None
    obj.visible = True
    scene.revision += 1
    index._warm_clouds()
    _join_warm_up()
    assert obj.shape._index is not None


def test_a_huge_scan_snaps_once_its_index_is_there(monkeypatch):
    monkeypatch.setattr(snaps_module, "_CLOUD_WAITS_OVER", 1000)
    scene = Scene()
    index = SnapIndex(scene)
    index.types["point"] = False
    obj = scene.add(_scan())
    index.types["point"] = True
    point = obj.shape.xyz[5]
    cam = _camera(point, distance=5.0)
    px, py = cam.project(point[None], W, H)[0, :2]
    index.find(cam, px, py, W, H)
    _join_warm_up()
    assert obj.shape._index is not None and index._indexing == []
    assert index.find(cam, px, py, W, H)[1] == "point"


@pytest.mark.parametrize("view", ["top", None])
@pytest.mark.parametrize("clip", [(), (np.array([0, 0, -1.0, 2.5]),)])
def test_a_scan_searched_in_steps_finds_the_nearest_point(monkeypatch, view,
                                                          clip):
    monkeypatch.setattr(snaps_module, "_CLOUD_BATCH", 500)
    scene = Scene()
    index = SnapIndex(scene)
    obj = scene.add(_scan())
    xyz = obj.shape.xyz
    if clip:
        xyz = xyz[xyz[:, 2] <= 2.5]
    for distance in (40.0, 6.0, 1.0):
        cam = _camera((10, 10, 2), view, distance)
        scr = cam.project(xyz, W, H)
        for px, py in ((450, 350), (300, 200), (610, 480), (20, 30)):
            d = np.hypot(scr[:, 0] - px, scr[:, 1] - py)
            d[scr[:, 2] <= 0] = np.inf
            got = index._cloud_point(obj, cam, px, py, W, H, 16.0, clip)
            if d.min() >= 16.0:
                assert got is None
                continue
            at = cam.project(np.array([got]), W, H)[0, :2]
            # within a pixel there is no telling points apart
            assert np.hypot(*(at - (px, py))) <= max(d.min(), 1.0) + 1e-6




@pytest.mark.parametrize("holed", [False, True])
def test_flat_nurbs_faces_are_cut_like_planes(holed):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    plain = g.make_box((0, 0, 0), 4.0, 6.0, 8.0)
    if holed:
        plain = g.boolean_difference(
            plain, g.make_box((1, 1, -1), 1.0, 2.0, 10.0))
    nurbs = BRepBuilderAPI_NurbsConvert(plain, True).Shape()
    scene = Scene()
    a, b = scene.add(plain), scene.add(nurbs)
    for eq in ((0, 0, -1.0, 3.0), (1.0, 0, 0, -1.5), (0.6, 0, 0.8, -3.0)):
        (pa, sa), (pb, sb) = _section_of(a, eq), _section_of(b, eq)
        assert len(pa) == len(pb) > 0
        for p, kind in pa:
            assert any(kind == k and np.allclose(p, q, atol=1e-6)
                       for q, k in pb)
        assert len(sa) == len(sb)


def test_cut_outlines_come_in_over_several_moves(monkeypatch):
    scene = Scene()
    objs = [scene.add(g.make_box((i * 0.1, 0, 0), 4.0, 6.0, 8.0))
            for i in range(3)]
    index = SnapIndex(scene)
    clip = (np.array([0, 0, -1.0, 3.0]),)
    whole = SnapIndex(scene)
    monkeypatch.setattr(snaps_module, "_SECTION_BUDGET_S", 1e9)
    points, segs = whole._sections(objs, clip)
    monkeypatch.setattr(snaps_module, "_SECTION_BUDGET_S", 1e-9)
    assert index._sections(objs, clip)[0] == []
    for _ in range(40):
        got = index._sections(objs, clip)
    assert got[0] == points and np.array_equal(got[1], segs)


@pytest.mark.parametrize("z", [0.0, 8.0])
def test_a_cut_lying_in_a_face_gives_each_edge_once(z):
    scene = Scene()
    box = scene.add(g.make_box((0, 0, 0), 4.0, 6.0, 8.0))
    points, segs = _section_of(box, (0, 0, -1.0, z))
    assert len(segs) == 4
    mids = {tuple(np.round(p, 6)) for p, k in points if k == "mid"}
    assert mids == {(2, 0, z), (2, 6, z), (0, 3, z), (4, 3, z)}


def test_int_on_a_cut_is_found_beside_a_mesh():
    from blackbyrd3d.core.mesh import MeshShape
    scene = Scene()
    scene.add(g.make_line((5, 5, -5), (5.5, 5, 5)))
    scene.add(MeshShape(np.array([[4, 4, 0], [6, 4, 0], [5, 7, 0.0]]),
                        np.array([[0, 1, 2]])))
    index = SnapIndex(scene)
    cam = _camera((5, 5, 0))
    clip = (np.array([0, 0, -1.0, 2.0]),)
    at = (5.35, 5, 2.0)
    px, py = cam.project(np.array([at]), W, H)[0, :2]
    hit = index.find(cam, px, py, W, H, clip=clip)
    assert hit[1] == "int" and np.allclose(hit[0], at, atol=1e-9)


def test_near_and_int_agree_with_and_without_a_cut():
    scene = Scene()
    scene.add(g.make_line((0, 0, 0), (10, 10, 0)))
    scene.add(g.make_line((0, 10, 0), (10, 0, 0)))
    scene.add(g.make_box((2, 2, -5), 1.0, 1.0, 3.0))
    index = SnapIndex(scene)
    index.types.update(near=True, mid=False)
    cam = _camera((5, 5, 0))
    for clip in ((), (np.array([0, 0, -1.0, 1.0]),)):
        px, py = cam.project(np.array([[5.0, 5.0, 0.0]]), W, H)[0, :2]
        hit = index.find(cam, px + 3, py, W, H, clip=clip)
        assert hit[1] == "int" and np.allclose(hit[0], (5, 5, 0), atol=1e-9)
        px, py = cam.project(np.array([[8.0, 8.0, 0.0]]), W, H)[0, :2]
        hit = index.find(cam, px, py, W, H, clip=clip)
        assert hit[1] == "near" and np.allclose(hit[0], (8, 8, 0), atol=1e-6)
