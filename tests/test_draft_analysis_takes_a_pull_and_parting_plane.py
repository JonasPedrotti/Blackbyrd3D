"""DraftAnalysis colours faces against a pull direction of your choice, and
with a parting plane the faces on the other mould half are read against
the opposite pull, so they no longer show as undercuts."""

from __future__ import annotations

import math

import numpy as np
import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt

from blackbyrd3d.commands import deform_cmds
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager

import blackbyrd3d.commands  # noqa: F401


class _Viewport:
    def __init__(self):
        self.display_mode = "shaded"
        self.draft_angle = 3.0
        self.draft_pull = (0.0, 0.0, 1.0)
        self.draft_parting = None

    def set_display_mode(self, mode):
        self.display_mode = mode

    def active_cplane(self):
        from blackbyrd3d.core.cplane import CPlane
        return CPlane()


def _run(*steps):
    scene = Scene()
    ctx = CommandContext(scene, SelectionManager(scene), History(scene))
    vp = _Viewport()
    ctx.viewport = vp
    proc = CommandProcessor(ctx)
    proc.run("draftanalysis")
    for step in steps:
        if isinstance(step, str):
            proc.provide_text(step)
        else:
            proc.provide(step)
    assert not proc.busy
    return vp


def test_the_simple_case_is_the_angle_and_enter():
    vp = _run("5")
    assert vp.display_mode == "draft"
    assert vp.draft_angle == 5
    assert vp.draft_pull == pytest.approx((0, 0, 1))
    assert vp.draft_parting is None


def test_pull_and_parting_are_options_that_ask_for_their_points():
    vp = _run("Pull", (0, 0, 0), (0, 4, 0), "Parting", (0, 7, 0), "3")
    assert vp.draft_pull == pytest.approx((0, 1, 0))
    assert vp.draft_parting == pytest.approx((0, 7, 0))
    assert vp.draft_angle == 3


def test_the_pull_is_drawn_as_an_arrow():
    lines = deform_cmds.pull_arrow((0, 0, 0), (10, 0, 0))
    assert lines[0] == [(0, 0, 0), (10, 0, 0)]
    left, tip, right = lines[1]
    assert tip == pytest.approx((10, 0, 0))
    assert left[0] == pytest.approx(8.5) and right[0] == pytest.approx(8.5)
    assert left[1] == pytest.approx(-right[1]) != 0


# -- drawn ------------------------------------------------------------------

@pytest.fixture
def window(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.set_view_layout("single")
    w.resize(800, 600)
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


def _colour_at(vp, point):
    image = vp.grabFramebuffer()
    ratio = image.width() / vp.width()
    (x, y, _z), = vp.camera.project(np.asarray([point], float),
                                    vp.width(), vp.height())
    c = image.pixelColor(int(round(x * ratio)), int(round(y * ratio)))
    return c.red(), c.green(), c.blue()


@pytest.mark.parametrize("home", [(0.0, 0.0, 0.0), (5.0e6, 0.0, 0.0)])
def test_the_foot_shows_as_an_undercut_until_a_parting_plane_is_set(
        window, home):
    w, vp = window
    x0, y0, z0 = home
    w.scene.add(BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0 - 10),
                                    40, 40, 20).Shape())
    cam = vp.camera
    cam.target = np.array([x0 + 20, y0 + 20, z0 - 10])
    cam.elevation = math.radians(-60)        # from below, on the foot
    cam.azimuth = math.radians(30)
    cam.distance = 150.0
    vp.draft_angle = 3.0
    vp.draft_pull = (0.0, 0.0, 1.0)
    vp.draft_parting = None
    vp.set_display_mode("draft")
    foot = (x0 + 20, y0 + 20, z0 - 10)
    r, g, _b = _colour_at(vp, foot)
    assert r > g, "without a parting plane the foot is an undercut"
    vp.draft_parting = (x0, y0, z0)
    vp.update()
    r, g, _b = _colour_at(vp, foot)
    assert g > r, "below the parting plane the foot pulls downwards"


def test_a_sideways_pull_reads_the_side_as_the_top(window):
    w, vp = window
    w.scene.add(BRepPrimAPI_MakeBox(40, 40, 20).Shape())
    cam = vp.camera
    cam.target = np.array([40.0, 20.0, 10.0])
    cam.elevation = math.radians(10)
    cam.azimuth = math.radians(0)
    cam.distance = 150.0
    vp.draft_angle = 3.0
    side = (40.0, 20.0, 10.0)
    vp.draft_pull = (0.0, 0.0, 1.0)
    vp.draft_parting = None
    vp.set_display_mode("draft")
    r, g, b = _colour_at(vp, side)
    assert b > r and b > g, "a vertical side needs draft along Z"
    vp.draft_pull = (1.0, 0.0, 0.0)
    vp.update()
    r, g, b = _colour_at(vp, side)
    assert g > r and g > b, "along X that side faces the pull"
