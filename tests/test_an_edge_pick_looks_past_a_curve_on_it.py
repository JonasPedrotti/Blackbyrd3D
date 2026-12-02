"""A trim curve left lying on the edge it cut took the click from that
edge, so Untrim could not pick the trim edge at all."""

import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui import viewport as vp_mod


def test_the_surface_edge_under_a_curve_is_picked():
    scene = Scene()
    srf = scene.add(g.planar_face(g.make_polyline(
        [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 0)])))
    scene.add(g.make_polyline([(0, 0, 0.01), (10, 0, 0.01)]))
    view = vp_mod.Viewport(scene, SelectionManager(scene))
    view.resize(800, 600)
    view.camera.set_standard_view("top")
    view.zoom_extents()
    x, y, _ = view.camera.project(np.array([[5.0, 0.0, 0.0]]),
                                  view.width(), view.height())[0]
    hit = view.pick_subobject(float(x), float(y), only="edge",
                              kinds=("solid", "surface"))
    assert hit is not None and hit[0] == srf.id and hit[1] == "edge"
