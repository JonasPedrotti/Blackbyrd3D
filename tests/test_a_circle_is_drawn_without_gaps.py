"""A circle seen at a slant is drawn whole, not dashed.

A circle is drawn as hundreds of segments a pixel or two long, each with a
round cap reaching past its ends. The caps took the depth of their end
point, so where the circle ran away from the eye the next segment lay a
hair behind the faint rim of the cap before it, lost the depth test there,
and half the circle came out as a dotted line (seen on a level mark's
circle, and on any circle in perspective).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g


@pytest.fixture
def window(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.set_view_layout("single")
    w.resize(1000, 750)
    w.show()
    vp = w.viewport
    vp.grabFramebuffer()
    if not (vp.isValid() and getattr(vp, "_mesh_prog", 0)):
        w.mark_saved()
        w.close()
        pytest.skip("no GL 3.3 to draw with here (CI runs offscreen)")
    yield w, vp
    w.mark_saved()
    w.close()


def _brightness_along(vp, image, points):
    """How much line there is round each point's place: the mean of the
    pixels within one of it, which a dotted line leaves dim."""
    ratio = image.width() / vp.width()
    scr = vp.camera.project(np.asarray(points, float),
                            vp.width(), vp.height())
    out = []
    for x, y in scr[:, :2] * ratio:
        out.append(np.mean([
            image.pixelColor(int(round(x)) + dx,
                             int(round(y)) + dy).lightness()
            for dx in (-1, 0, 1) for dy in (-1, 0, 1)]))
    return np.asarray(out)


@pytest.mark.parametrize("z", [0.0, 18.61])
def test_a_slanted_circle_has_no_gaps(window, z):
    w, vp = window
    w.scene.units = "m"
    w.scene.add(g.make_circle((0.0, 0.0, z), 1.0))
    cam = vp.camera
    cam.target = np.array([0.5, 0.0, z - 0.6])
    cam.elevation = math.radians(25)
    cam.azimuth = math.radians(-100)
    cam.distance = 7.0
    image = vp.grabFramebuffer()
    angles = np.linspace(0.0, 2 * math.pi, 720, endpoint=False)
    points = [(math.cos(a), math.sin(a), z) for a in angles]
    light = _brightness_along(vp, image, points)
    # the half running away from the eye against the half coming back
    away = light[(angles < math.pi / 2) | (angles > 3 * math.pi / 2)].mean()
    back = light[(angles > math.pi / 2) & (angles < 3 * math.pi / 2)].mean()
    assert min(away, back) > 0.85 * max(away, back), \
        f"one half of the circle is dotted: {away:.0f} against {back:.0f}"
