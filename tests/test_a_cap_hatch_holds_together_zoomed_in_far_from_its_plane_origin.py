"""A cap's hatch stays lines zoomed in on millimetres of a big plane.

The hatch was counted from the clipping plane's origin, in periods. Zoomed
in on a few millimetres of a cut metres away from it, that count ran past
what the shader's numbers hold and the lines fell apart into noise. It is
now counted from the middle of the picture, its phase there worked out in
full precision and brought back within one repeat: the same lines, in the
same places, from small numbers.
"""

from __future__ import annotations

import math

import numpy as np

from blackbyrd3d.ui import section_caps as caps


def _phase(t):
    return (t + 0.5) % 1.0


def test_lines_from_the_middle_are_the_lines_from_the_origin():
    period, angle = 1.5e-5, math.radians(45)
    at = np.array([3.21, -1.7])                  # metres from the origin
    shift, _ = caps.hatch_shifts(at, period, angle)
    n = np.array([-math.sin(angle), math.cos(angle)])
    for x in (np.zeros(2), np.array([2e-4, -1e-4]), np.array([1e-3, 7e-4])):
        whole = _phase(float((at + x) @ n) / period)
        local = _phase(float(x @ n) / period + shift[0])
        assert abs(whole - local) < 1e-6


def test_a_pattern_family_keeps_its_rows_and_dashes():
    fam = (math.cos(0.3), math.sin(0.3), 0.2, 0.1, 0.25, 1.0, (0.5, -0.25))
    period = 1e-5
    at = np.array([2.5, 4.75])
    _, c = caps.hatch_shifts(at, period, 0.0, (fam,))
    cs, sn, ox, oy, dx, dy, dashes = fam
    run = sum(abs(d) for d in dashes)

    def where(along, across):
        row = math.floor(across / dy + 0.5)
        return across - row * dy, (along - row * dx) % run

    x = np.array([3e-5, -2e-5]) / period
    q = at / period + x - (ox, oy)
    whole = where(q @ (cs, sn), q @ (-sn, cs))
    local = where(x @ (cs, sn) + c[0, 0], x @ (-sn, cs) + c[0, 1])
    assert np.allclose(whole, local, atol=1e-4)
    assert abs(c[0, 1]) <= dy / 2 + 1e-9 and 0 <= c[0, 0] < run


def test_the_middle_of_a_top_view_lies_on_its_plane():
    from blackbyrd3d.ui.camera import Camera
    cam = Camera()
    cam.set_standard_view("top")
    cam.target = np.array([683872.0, 5140945.0, 1400.0])
    cam.distance = 0.002
    mvp = cam.proj_matrix(800, 600) @ cam.view_matrix()
    at = caps.sheet_middle(mvp, (683870.0, 5140940.0, 1406.0), (0, 0, 1))
    assert np.allclose(at, (683872.0, 5140945.0, 1406.0), atol=1e-6)


def test_a_hatch_line_stays_a_hairline_however_small_a_pixel_gets():
    # a fixed floor in model units made the lines blur wider than a
    # pixel once a pixel was smaller than that floor
    from blackbyrd3d.ui.section_caps import CAP_FRAG
    lines = CAP_FRAG.split("float lines(")[1].split("}")[0]
    assert "max(fwidth(t), uPeriod *" in lines
