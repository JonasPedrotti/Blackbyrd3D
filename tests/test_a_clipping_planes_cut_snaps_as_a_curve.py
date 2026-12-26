"""The outline a clipping plane cuts out of a solid snaps like a curve.

Where the plane crosses an edge was already an intersection. The outline
itself, the line the cut draws in the plane's colour, offered nothing
else: not the middle of a side of a box cut across, not the centre and
quadrants of a cylinder cut across, not Near anywhere along it. It now
offers them all, and the middle of the cut face of a box as a centre.
Its corners stay Int, and a plane switched off cuts nothing to snap to.
"""

from __future__ import annotations

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SNAP_TYPES, SnapIndex
from blackbyrd3d.ui.camera import Camera
from blackbyrd3d.ui.viewport import clip_equation

SIZE = (900, 700)
CUT_ABOVE = [clip_equation((0, 0, 0), (0, 0, 1))]


def _above():
    cam = Camera()
    cam.set_standard_view("perspective")
    cam.target = np.zeros(3)
    cam.distance = 80.0
    return cam


def _find(index, point, clip=CUT_ABOVE):
    cam = _above()
    px, py = cam.project(np.asarray([point], float), *SIZE)[0, :2]
    return index.find(cam, px, py, *SIZE, clip=clip)


def _only(*kinds):
    return {k: k in kinds for k in SNAP_TYPES}


@pytest.fixture
def box():
    scene = Scene()
    scene.add(g.make_box((-4, -4, -4), 8, 8, 8))
    return SnapIndex(scene)


@pytest.fixture
def cylinder():
    scene = Scene()
    scene.add(g.make_cylinder((0, 0, -4), 3, 8))
    return SnapIndex(scene)


def test_the_middle_of_a_cut_side_snaps(box):
    hit = _find(box, (-4, 1, 0))
    assert hit[1] == "mid"
    assert hit[0] == pytest.approx((-4, 0, 0), abs=1e-6)


def test_the_middle_of_a_cut_face_snaps_as_a_centre(box):
    box.types = _only("center")
    hit = _find(box, (0.5, 0.5, 0))
    assert hit[1] == "center"
    assert hit[0] == pytest.approx((0, 0, 0), abs=1e-6)


def test_the_corners_of_a_cut_stay_intersections(box):
    hit = _find(box, (4, 4, 0))
    assert hit[1] == "int"


def test_a_cut_cylinder_offers_its_centre_and_quadrants(cylinder):
    cylinder.types = _only("center", "quad")
    assert _find(cylinder, (0.3, 0.3, 0))[1] == "center"
    hit = _find(cylinder, (0.3, 3, 0))
    assert hit[1] == "quad"
    assert hit[0] == pytest.approx((0, 3, 0), abs=1e-6)


def test_near_runs_along_the_cut(cylinder):
    cylinder.types = _only("near")
    on = (3 * np.cos(1.0), 3 * np.sin(1.0), 0)
    hit = _find(cylinder, on)
    assert hit[1] == "near"
    assert hit[0] == pytest.approx(on, abs=0.05)


def test_without_a_plane_the_outline_is_not_there(cylinder):
    cylinder.types = _only("quad")
    hit = _find(cylinder, (0.3, 3, 0), clip=())
    assert hit is None or hit[0][2] != pytest.approx(0, abs=1e-6)
