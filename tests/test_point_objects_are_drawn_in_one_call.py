"""A survey file with thousands of point objects drew each one on its own:
an upload, a program switch and a draw call per point, every frame. 7160
points took the frame to over half a second. Plain points now share one
draw, and their buffer is only filled again when the points change."""

import numpy as np

from blackbyrd3d.core import geometry
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui import viewport as vp_mod

from tests.test_viewport_perf import _FakeGpu, _GLRecorder, _mvp


class _FakeMarkers:
    def __init__(self):
        self.vao, self.count, self.uploads = 7, 0, 0
        self.points = None

    def update(self, points):
        self.uploads += 1
        self.count = len(points)
        self.points = points


def _viewport(monkeypatch, count, origin=(0.0, 0.0, 0.0)):
    gl = _GLRecorder()
    monkeypatch.setattr(vp_mod, "GL", gl)
    scene = Scene()
    rng = np.random.default_rng(5)
    for i in range(count):
        p = np.asarray(origin) + rng.uniform(-10, 10, 3)
        scene.add(geometry.make_point(tuple(p)), name=f"p{i}")
    view = vp_mod.Viewport(scene, SelectionManager(scene))
    view.resize(800, 600)
    view._mesh_prog, view._line_prog, view._thick_prog = 11, 12, 13
    view._marker_prog = 14
    view._max_line_width = 1.0
    view._markers = _FakeMarkers()
    view._preview = _FakeMarkers()
    for obj in scene.all():
        view._gpu[obj.id] = _FakeGpu(lines=0, mesh_key=obj.mesh.uid)
    return view, gl


def test_many_points_cost_one_draw(monkeypatch):
    view, gl = _viewport(monkeypatch, 500)
    mvp, v = _mvp(view)
    view._draw_objects(mvp, v)
    assert view._markers.count == 500
    assert gl.draws <= 3, f"{gl.draws} draw calls for 500 points"


def test_the_buffer_is_filled_once_until_the_points_change(monkeypatch):
    view, _gl = _viewport(monkeypatch, 50)
    mvp, v = _mvp(view)
    view._draw_objects(mvp, v)
    view._draw_objects(mvp, v)
    assert view._markers.uploads == 1
    obj = view.scene.all()[0]
    view.selection.set([obj.id])
    view._draw_objects(mvp, v)
    assert view._markers.uploads == 2 and view._markers.count == 49


def test_far_points_go_up_as_offsets(monkeypatch):
    """Survey coordinates are six digits; as float32 they would land on a
    grid of several centimetres, so the buffer holds offsets from an anchor."""
    view, _gl = _viewport(monkeypatch, 20, origin=(694115.0, 5340000.0, 400.0))
    mvp, v = _mvp(view)
    view._draw_objects(mvp, v)
    assert view._markers_anchor is not None
    assert float(np.abs(view._markers.points).max()) < 100.0


def test_plain_markers_are_pulled_toward_the_eye():
    """Plain markers are depth tested so a scan in front hides them, and
    pulled a little toward the camera so the surface they sit on does not."""
    from blackbyrd3d.ui.camera import Camera
    cam = Camera()
    to, pull = vp_mod.marker_pull(cam.proj_matrix(800, 600) @ cam.view_matrix())
    assert to[3] == 1.0 and 0 < pull < 0.05
    assert np.allclose(to[:3], cam.position, atol=1e-6)
    cam.projection = "parallel"
    to, pull = vp_mod.marker_pull(cam.proj_matrix(800, 600) @ cam.view_matrix())
    assert to[3] == 0.0 and pull > 0
