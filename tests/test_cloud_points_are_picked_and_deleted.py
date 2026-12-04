"""Ctrl+Shift and a band pick points out of a point cloud, and Delete takes
them out of the scan."""

import numpy as np
import pytest
from PySide6.QtCore import Qt

from blackbyrd3d.commands import edit
from blackbyrd3d.core.pointcloud import PointCloudShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui import viewport as vp_mod

CTRL_SHIFT = (Qt.KeyboardModifier.ControlModifier
              | Qt.KeyboardModifier.ShiftModifier)


def _grid(n=20, origin=(0.0, 0.0, 0.0)):
    xs, ys = np.meshgrid(np.arange(n, dtype=float), np.arange(n, dtype=float))
    pts = np.column_stack([xs.ravel(), ys.ravel(), np.zeros(n * n)])
    rgb = np.arange(n * n * 3).reshape(-1, 3) % 256
    return PointCloudShape(pts + np.asarray(origin), rgb=rgb)


def _scene(cloud):
    scene = Scene()
    obj = scene.add(cloud, name="scan")
    return scene, SelectionManager(scene), obj


def test_without_keeps_the_rest_in_order_with_their_colours():
    cloud = _grid(4)
    rest = cloud.without([0, 5, 15])
    keep = [i for i in range(16) if i not in (0, 5, 15)]
    assert rest.count == 13
    assert np.array_equal(rest.rgb, cloud.rgb[keep])
    assert np.allclose(rest.xyz, cloud.xyz[keep])


def test_picks_add_up_and_a_new_selection_drops_them():
    scene, sel, obj = _scene(_grid(4))
    sel.add_cloud_points({obj.id: [3, 1]})
    sel.add_cloud_points({obj.id: [1, 7]})
    assert sel.cloud_points[obj.id].tolist() == [1, 3, 7]
    sel.set([])
    assert sel.cloud_points == {}


def test_picks_on_a_cloud_that_changed_are_forgotten():
    scene, sel, obj = _scene(_grid(4))
    sel.add_cloud_points({obj.id: [1, 2]})
    scene.replace_shape(obj.id, obj.shape.without([0]))
    assert sel.cloud_points == {}


@pytest.mark.parametrize("origin", [(0.0, 0.0, 0.0), (694000.0, 5187000.0, 400.0)])
def test_the_band_takes_exactly_the_points_inside_it(origin):
    cloud = _grid(20, origin)
    scene, sel, obj = _scene(cloud)
    view = vp_mod.Viewport(scene, sel)
    view.resize(800, 600)
    view.camera.zoom_extents(obj.bbox(), 800 / 600)
    rect = (250, 180, 520, 420)
    view._band_pick(*rect, False, CTRL_SHIFT)
    scr = view.camera.project(cloud.xyz, 800, 600)
    inside = np.flatnonzero((scr[:, 0] >= rect[0]) & (scr[:, 0] <= rect[2])
                            & (scr[:, 1] >= rect[1]) & (scr[:, 1] <= rect[3]))
    assert len(inside) and sel.cloud_points[obj.id].tolist() == inside.tolist()
    assert sel.ids == []


class _Ctx:
    def __init__(self, scene, sel):
        self.scene, self.selection, self.said = scene, sel, []

    def echo(self, text):
        self.said.append(text)


def test_delete_takes_the_picked_points_out_of_the_scan():
    scene, sel, obj = _scene(_grid(4))
    sel.add_cloud_points({obj.id: [0, 1, 2]})
    assert edit._delete_cloud_points(_Ctx(scene, sel))
    assert scene.get(obj.id).shape.count == 13
    assert sel.cloud_points == {}


def test_deleting_every_point_deletes_the_cloud():
    scene, sel, obj = _scene(_grid(3))
    sel.add_cloud_points({obj.id: range(9)})
    edit._delete_cloud_points(_Ctx(scene, sel))
    assert scene.get(obj.id) is None
