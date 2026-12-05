"""A big scan gets its snap index in the background, so the first snap
while drawing does not stall for seconds, even far from the origin."""

import threading

import numpy as np

from blackbyrd3d.core.pointcloud import PointCloudShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SnapIndex
from blackbyrd3d.ui.camera import Camera

FAR = np.array([2_600_000.0, 1_200_000.0, 400.0])


def big_cloud():
    rng = np.random.default_rng(1)
    return PointCloudShape(rng.random((50_000, 3)) * [20, 20, 3] + FAR)


def wait_for_warm_up():
    for thread in threading.enumerate():
        if thread.name == "cloud-snap-index":
            thread.join(30)


def test_a_cloud_in_the_scene_is_indexed_without_a_snap():
    scene = Scene()
    obj = scene.add(big_cloud())
    SnapIndex(scene)
    wait_for_warm_up()
    assert obj.shape._index is not None and obj.shape._index[0] is not None


def test_a_cloud_added_later_is_indexed_too_and_still_snaps():
    scene = Scene()
    index = SnapIndex(scene)
    cloud = big_cloud()
    obj = scene.add(cloud)
    wait_for_warm_up()
    built = obj.shape._index
    assert built is not None

    target = tuple(cloud.xyz[123])
    cam = Camera()
    cam.set_standard_view("top")
    cam.target = np.asarray(target)
    cam.distance = 5.0
    px, py = cam.project(np.asarray([target]), 900, 700)[0, :2]
    hit = index.find(cam, px, py, 900, 700)
    assert hit is not None and hit[1] == "point"
    assert obj.shape._index is built
