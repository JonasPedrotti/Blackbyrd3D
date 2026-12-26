"""Zooming in stops where the picture still holds together.

A view of a millimetre of a drawing tens of metres across is past what the
graphics card's numbers resolve: faces, their edges and a cut's hatch no
longer line up and the picture falls apart. The nearest the camera comes
is a fraction of the drawing, not a fixed floor, so a millimetre-scale
part still fills the frame (GitHub #5).
"""

from __future__ import annotations

import numpy as np

from blackbyrd3d.ui.camera import NEAREST_FRACTION, Camera


def _camera(size):
    cam = Camera()
    cam.drawing_bounds = (np.zeros(3), np.array([size, 0.0, 0.0]))
    cam.distance = 1.0
    return cam


def test_a_big_drawing_stops_short():
    cam = _camera(40.0)
    cam.zoom(500)
    assert cam.distance == 40.0 * NEAREST_FRACTION


def test_a_tiny_part_still_fills_the_frame():
    cam = _camera(0.005)
    cam.zoom(500)
    assert cam.distance < 0.001


def test_zoom_extents_on_a_point_keeps_to_the_floor_too():
    cam = _camera(40.0)
    cam.zoom_extents((np.ones(3), np.ones(3)))
    assert cam.distance >= 40.0 * NEAREST_FRACTION
