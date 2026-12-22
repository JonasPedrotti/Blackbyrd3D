"""A Top view bands and snaps what stands above its eye plane.

A parallel view's eye sits at the zoom distance above its target. Zoomed in
on a tall part, that is inside the part, and what stands above it is drawn
all the same. A vertical edge seen from above is a single point on screen:
Ctrl+Shift and a band round it has to hold it, and its upper end has to
snap, wherever the eye plane happens to be.
"""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager

CTRL_SHIFT = (Qt.KeyboardModifier.ControlModifier
              | Qt.KeyboardModifier.ShiftModifier)


@pytest.fixture
def vp():
    if not QApplication.instance():
        QApplication([])
    from blackbyrd3d.ui.viewport import Viewport
    scene = Scene()
    view = Viewport(scene, SelectionManager(scene))
    view.resize(800, 600)
    view.camera.set_standard_view("top")
    try:
        yield view
    finally:
        view.deleteLater()
        QApplication.processEvents()


def _tower(vp):
    """A slim box far taller than it is wide, so the zoomed Top view's eye
    plane ends up well inside it."""
    obj = vp.scene.add(g.make_box((0, 0, 1000), 10, 10, 200), name="Tower")
    vp.zoom_extents()
    top = obj.mesh.bounds()[1][2]
    assert vp.camera.project(np.array([[0.0, 0.0, top]]), 800, 600)[0, 2] < 0, (
        "the test needs the top above the eye plane")
    return obj


def _vertical_edge(obj, corner):
    mesh = obj.mesh
    segs = mesh.to_world(mesh.local_edges).reshape(-1, 2, 3)
    for i, (a, b) in enumerate(segs):
        if (np.allclose(a[:2], corner) and np.allclose(b[:2], corner)
                and abs(a[2] - b[2]) > 1):
            return int(mesh.edge_of_segment[i])
    raise AssertionError("no vertical edge at that corner")


def _round(vp, point, pad=6.0):
    x, y, _ = vp.camera.project(np.asarray([point], float), 800, 600)[0]
    return x - pad, y - pad, x + pad, y + pad


def test_a_window_round_a_vertical_edge_holds_it(vp):
    tower = _tower(vp)
    edge = _vertical_edge(tower, (10, 10))

    vp._band_pick(*_round(vp, (10, 10, 1100)), False, CTRL_SHIFT)

    held = {(oid, i) for oid, k, i in vp.selection.subobjects if k == "edge"}
    assert (tower.id, edge) in held


def test_ctrl_shift_on_the_spot_offers_the_point_and_the_edge(vp):
    """Seen from above the edge is drawn as its top corner, so a click
    there cannot say which is meant: the list offers both."""
    tower = _tower(vp)
    edge = _vertical_edge(tower, (10, 10))
    pts = vp.held_points(tower)
    corner = int(np.argmin(np.linalg.norm(pts - (10, 10, 1200), axis=1)))

    stacked = vp._points_with((tower.id, "vertex", corner))

    assert stacked[0] == (tower.id, "vertex", corner)
    assert (tower.id, "edge", edge) in stacked


def test_an_edge_without_length_is_never_offered(vp):
    """A cone's tip is an edge to the kernel, one with no length: neither
    the list nor a band offers it."""
    cone = vp.scene.add(g.make_cone((0, 0, 0), 5, 0, 10), name="Cone")
    vp.zoom_extents()
    pts = vp.held_points(cone)
    tip = int(np.argmin(np.linalg.norm(pts - (0, 0, 10), axis=1)))

    assert vp._points_with((cone.id, "vertex", tip)) == [
        (cone.id, "vertex", tip)]
    vp._band_pick(*_round(vp, (0, 0, 10)), False, CTRL_SHIFT)
    assert not [p for p in vp.selection.subobjects if p[1] == "edge"]


def test_a_slanted_edge_stands_alone(vp):
    tower = _tower(vp)
    top = _vertical_edge(tower, (10, 10))
    flat = next(i for i in range(12) if i != top
                and vp._end_on_spot(tower, i, vp._eye(), 800, 600) is None)

    assert vp._points_with((tower.id, "edge", flat)) == [
        (tower.id, "edge", flat)]


def test_the_upper_end_of_a_vertical_edge_snaps(vp):
    _tower(vp)
    x, y, _ = vp.camera.project(np.array([[10.0, 10.0, 1200.0]]), 800, 600)[0]

    hit = vp.snaps.find(vp.camera, x, y, 800, 600)

    assert hit is not None and hit[1] == "end"
    assert np.allclose(hit[0], (10, 10, 1200))


def test_the_snap_label_shows_by_a_point_above_the_eye(vp):
    """The snap's name is written beside it; above the eye plane it was
    taken for a point behind the camera and left out."""
    _tower(vp)

    assert vp._readout_anchor((10.0, 10.0, 1200.0)) is not None


def test_points_on_one_pixel_always_give_the_nearest(vp):
    """A box's top and bottom corner are one pixel from above. Which one a
    snap takes, and so the names it shows, must not flicker with the
    cursor's last fraction of a pixel: the nearer one wins every time."""
    vp.scene.add(g.make_box((0, 0, 0), 10, 10, 10), name="Box")
    vp.zoom_extents()
    x, y, _ = vp.camera.project(np.array([[10.0, 10.0, 10.0]]), 800, 600)[0]

    taken = {tuple(np.round(vp.snaps.find(vp.camera, x + dx, y + dy,
                                          800, 600)[0], 6))
             for dx in np.linspace(-3, 3, 13) for dy in np.linspace(-3, 3, 13)}

    assert taken == {(10, 10, 10)}


def test_a_pole_has_no_middle_to_snap_to():
    from blackbyrd3d.core.snaps import _static_snap_points
    sphere = g.make_sphere((0, 0, 0), 5)

    mids = [p for p, kind in _static_snap_points(sphere) if kind == "mid"]

    assert not any(np.allclose(p, (0, 0, 5)) or np.allclose(p, (0, 0, -5))
                   for p in mids)


def test_a_held_edge_seen_end_on_is_marked_at_its_near_end(vp):
    """From above a held upright edge has no length to draw in gold, so it
    is marked with a disc where it is seen: its top."""
    tower = _tower(vp)
    vp.selection.set_subobjects([(tower.id, "edge",
                                  _vertical_edge(tower, (10, 10)))])

    [at] = vp._held_edges_end_on()

    assert np.allclose(at, (10, 10, 1200))
    vp.camera.set_standard_view("front")
    assert vp._held_edges_end_on() == []
