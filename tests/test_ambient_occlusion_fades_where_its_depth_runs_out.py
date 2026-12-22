"""Zoomed far into a big drawing in a parallel view, the occlusion's search
radius spans only a few steps of its 24 bit depth and shades noise, so it
fades out there and comes back as the view draws away."""

from __future__ import annotations

from blackbyrd3d.ui.ambient_occlusion import fade
from blackbyrd3d.ui.camera import ortho, perspective


def _parallel(half_h: float, depth: float):
    return ortho(-half_h, half_h, -half_h, half_h, -depth / 2, depth / 2)


def test_a_view_of_the_whole_drawing_keeps_all_of_it():
    assert fade(_parallel(20.0, 80.0), 800) == 1.0


def test_zoomed_to_a_fraction_of_a_millimetre_it_is_gone():
    assert fade(_parallel(2e-4, 80.0), 800) == 0.0


def test_it_fades_rather_than_snaps():
    values = [fade(_parallel(h, 80.0), 800)
              for h in (1e-4, 3e-4, 1e-3, 3e-3, 1e-2)]
    assert values == sorted(values)
    assert any(0.0 < v < 1.0 for v in values)


def test_a_perspective_view_keeps_it():
    assert fade(perspective(45.0, 1.0, 1e-4, 100.0), 800) == 1.0
